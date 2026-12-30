# AtlasInfer v0.2.26 对接、标准 `:8081` RSI 审批控制面与推理部署/监控界面需求规格

> **文档状态**：需求提案（docs-only，供整体层 `altasfabric-review` 与跨端交接面 `fabric-main` 评审，承接 [#258](https://github.com/vincentlau2046/atlasfabric/pull/258) 确立的「P1 发版后、P2 增量复核前」需求冻结与 Linux 资产登记窗口）。
>
> **AtlasFabric 基线**：`origin/main@b70914f`（`v0.1.69` + [#249](../local-inference-phase-one/plan.md) / [#253](../local-inference-phase-one/progress.md) / [#258](../local-inference-phase-one/acceptance.md)；尊重在途 [#256](https://github.com/vincentlau2046/atlasfabric/pull/256) 对 P1 全局实现线的所有权及 [#257](https://github.com/vincentlau2046/atlasfabric/pull/257) 对外部上游复测台账的记录，本 PR 零代码改动、零版本位变更、不与 #256/#257 产生文件冲突）。
>
> **AtlasInfer 对齐基线**：**`AtlasInfer v0.2.26`**（[`b9d690ddc`](https://github.com/vincentlau2046/AtlasInfer/tree/v0.2.26)，引擎提交 `0015d7881` + RSI 去混杂修补 `4aa6fbbef`，统一离线 OCI 镜像 `atlasinfer:0.2.26-sm120a`，[完整接口、遥测与 `/v1/rsi/*` 机器契约见 interface-contract.md](./interface-contract.md)）。

---

## 1. 背景、口径对齐与边界裁决

### 1.1 从 `v0.2.21` 到 `v0.2.26` 的关键产品演进

自本提案初稿（`v0.2.21`）以来，AtlasInfer 已连续完成**商用化三阶段（`v0.2.22`–`v0.2.24`）**与 **RSI 引擎及闲时编排双阶段（`v0.2.25` Phase 1 + `v0.2.26` Phase 2）**，全部经单卡 RTX 5090 D 32 GB 实机闭环验收：

1. **统一离线交付包与真实版本注入（`v0.2.22`–`v0.2.26`）**：
   - 统一离线镜像 `atlasinfer:0.2.26-sm120a`（`559.4 MiB`，本地 ID `sha256:a6394e33e37899c27b9798b46a4280e2119618615767726b4472bed46755243d`，35 文件自包含离线包 `export-offline-bundle.sh` / `verify-and-load.sh` / `atlasinfer-doctor.py`）已彻底消除 `untagged+unknown`，二进制、`/healthz`、`X-NInfer-Version` 与 `/v1/status.build_version` 均统一上报真实版本 `0.2.26+0015d7881`。
   - 同时承载两款单卡 RTX 5090 / 5090 D 32 GB 主力模型：**Meta Muse Glimmer 1.5 30B NVFP4**（单文件 v4，17.98 GiB，无外置 PLE，EvalPlus HumanEval+ `92.68%` / MBPP+ `76.19%` / BFCL v3 `92.10%` 公开认证，提速 3.48× 零退化；支持 `ATLASINFER_VISION=1` 流式 `overlay`）与 **Qwen4-35B-A3B NVFP4**（v3 + 40 GiB `O_DIRECT` PLE 表）。
   - **严格硬件认证边界**：仅宣称与支持 **单卡 NVIDIA Blackwell（RTX 5090 / RTX 5090 D 32 GB，`sm_120a`，Linux x86_64）**；其他卡代际与多卡拓扑未经实机认证。
2. **商用安全基线、韧性自愈与 15 分钟耐力烤机（`v0.2.22`–`v0.2.24`）**：
   - 容器默认 `--read-only --tmpfs /tmp:rw,nosuid,nodev,size=256m --cap-drop=ALL`、`--disk-kv-gib 32` 自动磁盘配额与启动孤儿 `.tmp` 清理；
   - `docker/entrypoint.sh` 支持通过环境变量 `ATLASINFER_ADMIN_TOKEN` / `ATLASINFER_API_KEY` 进程替换注入 `--config`（`docker inspect` 零明文令牌泄漏），保护全部 `/admin/*` 与 `/v1/rsi/*` 写接口；
   - 落地 `ENOSPC` 满盘熔断与损坏 `.img` 自动清理、4 档 PLE 读尾暂停退避、三协议流式 `POST /v1/requests/:id/cancel` 槽位快速回收（`83–120 ms`）、Muse 冷启动全量 CUDA Graph 预捕获与冷预填防饥饿老化；
   - 双模型各通过 15 分钟商业耐力烤机（Muse 3,600 轮 / 1,435 次在线 LRU 驱逐；Qwen4 3,384 轮 / 1,331 次在线 LRU 驱逐，双双 `stalls_1s=0`、`fd_drift=0`、`swap=0`）与 `22/22` Prometheus/Grafana 指标活体契约校验。
3. **RSI 控制面架构升级（`v0.2.25` + `v0.2.26`——极大减轻 AtlasFabric 负担）**：
   - **L1 无锁热调优原语（`v0.2.25`）**：引擎内新增 11 项无锁 Class A 运行期热更新超参（`GET/PATCH /admin/runtime-knobs`、`POST /admin/runtime-knobs/reset`，事务性全量校验 400 原子拒绝）与零 Prompt 匿名负载指纹（`GET/POST /v1/rsi/workload-profile`，仅存直方图 + 瓶颈信号 + `idle_seconds`），无需重启容器即可热生效（实测 Muse `draft_tokens_cap 0→7` 去混杂提速 `+89.7%`，双模型 `think_stitch_enabled` 零重启热切生效）。
   - **L2/L3 闲时可抢占自优化编排器 + 标准 `:8081` `/v1/rsi/*` 审批端口（`v0.2.26`）**：
     - 轻量级宿主机守护进程（`scripts/atlasinfer-rsi daemon` / `deploy/systemd/atlasinfer-rsi.service`）通过共享缓存目录中的 `AF_UNIX` 套接字 `/cache/rsi/control.sock`（权限 `0600`）自动挂载到引擎管理口 `:8081`，对外统一暴露全部标准 `/v1/rsi/*` REST JSON 契约（**零额外暴露端口、运行容器零 Python 膨胀**）。
     - 引擎内置鉴权零污染探针（`X-Atlas-Rsi-Probe: 1`，0 污染用户画像与空闲计时）与 `< 1 ms` 条件变量抢占端点（`GET /v1/rsi/preempt-watch`；RTX 5090 D 实测真实前台请求到达后 **`2.93–4.83 ms`** 内中断试验并还原基线热参）。
     - 内置去混杂（per-trial `trial_nonce`）负载匹配影子基准 + 4/4 确定性精度金丝雀、Linux `O_DIRECT` Class C NVMe pSLC 拐点标定、24h 灰度退化自动回滚看门狗与不可变审计账本。
   - **跨仓缺口全面收口**：初稿披露的 5 项缺口中，引擎侧 **G1 / G2 / G3 / G5 已全部闭合**，仅剩 AtlasFabric 侧 **G4**（Anthropic `/v1/messages` 本地无密钥代理，关联 #21）。

### 1.2 与现有 SDD / PR 的口径对齐

| 对齐项 | 现状引用 | 本需求口径（统一事实源） |
| --- | --- | --- |
| AtlasInfer 版本号 | `#249` 引用 `v0.2.9`；`#257` 引用 `0.3.0`；初稿引用 `v0.2.21` | Linux Blackwell 受管基线统一锚定 **`AtlasInfer v0.2.26`**（`0.2.x` 主线，二进制 `/healthz`、`/v1/status.build_version`、`ORIGIN.json` 与本地 OCI 镜像 ID 四位一体核验）。 |
| Linux 默认与双模型 | `#258` 裁决 Linux 不套用 Mac 4B 限制，采用所选 AtlasInfer 默认模型 | 同时支持 **`muse-glimmer-1.5-30b-nvfp4`**（单文件无外置 PLE、64K/C8、已完成公开精度认证、建议作为通用 Coding Agent 默认首选）与 **`qwen4-35b-a3b-nvfp4`**（32K/C8、带 40 GiB PLE 表、高吞吐稀疏 MoE 备选），均以用户本机已校验文件 + SHA-256 登记启动，**禁止自动下载或静默覆盖现有服务**。 |
| 实施分期与闸门 | `#253` 预排 P1=`0.1.70`..P4=`0.1.73`；`#258` 规定 P1 发版后暂停，P2 复核后开工 | **完全遵守既有闸门**：P1（#256）先闭环；本需求中 **P2/P3/P4 项**作为 `#249` 首期实施的增量需求输入；**Phase 2/3 项**（全量监控四面板、对接 `:8081/v1/rsi/*` 的审批与策略控制台 UI）排在 P4 只读验收之后实施，不打乱 `0.1.70–0.1.73` 槽位。 |
| 控制台信息架构 | `o5-webui-workbench-design.md` 固定 6 个四字工作台 | **不新增第 7 个顶级侧栏入口**。部署管理、实时监控、RSI 审批全部收口到 **`#/local`（本地推理）** 的实例向导与实例详情三子页签中；`#/status` 与 `#/usage` 仅做轻量态势联动。Mac 端无符合条件的 Linux AtlasInfer 实例时自动隐藏专属面板。 |

### 1.3 双仓职责边界（`v0.2.26` 架构收敛后的清晰解耦）

| 职责域 | AtlasInfer（引擎容器 + RSI 守护侧）拥有 | AtlasFabric（网关与 `#/local` 控制台）拥有 |
| --- | --- | --- |
| 容器与宿主资源仲裁 | 单实例只读根容器、24 GiB Cgroup 零影子加载、异步落盘、满盘/坏块自愈、32 GiB 自动配额 | `device.py` 宿主硬件探测、P1 `host_leases.py` 跨根独占锁与 GPU 租约、Docker 容器启停/标签归属/运行代管理、`-t 90` 优雅停机与环境变量令牌注入 |
| 协议入口与路由 | `:8080` OpenAI `/v1/chat/completions` + Anthropic `/v1/messages` + `POST /v1/requests/:id/cancel` | 统一回环/局域网代理入口（`:9200`）、API Key 鉴权、模型池调度与跨位回退、双协议无损透传与零出站兜底 |
| 监控与零 Prompt 画像 | `:8081` 只读遥测源（`/v1/status`、`/metrics` 40 项指标、`/debug/*`、`/v1/rsi/workload-profile`）与 `/admin/metrics/reset` | 有界/防重定向/运行代校验的采集适配器、告警分级渲染、时序轮询与四面板可视化（管理口失联绝不污染路由健康账本） |
| **RSI 运行时与审批控制** | **拥有完整 L0–L3 运行时**：11 项 Class A 无锁热参（`/admin/runtime-knobs`）、零污染探针 + 毫秒抢占（`/v1/rsi/preempt-watch`）、去混杂影子基准 + 4/4 精度金丝雀、Class C NVMe 标定、24h 灰度自动回滚看门狗、不可变审计账本，并在 **`:8081` 暴露标准 `/v1/rsi/*` REST JSON 契约** | **轻量化标准 HTTP 消费端 + Class B 重启仲裁**：直接调用 `:8081` `/v1/rsi/*`（零 CLI 子进程拼接、零重复状态机）展示策略配置、负载画像、提案对比卡片、一键批准/拒绝/回滚与审计时间线；仅当提案标记 **`requires_restart: true`（Class B 拓扑变更）** 时，由 AtlasFabric 经 P1 `host_leases.py` 编排闲时维护窗重启 |

---

## 2. 需求总览与分期追踪矩阵

| 需求 ID | 所属域 | 需求摘要 | 目标阶段 | 核心验收判据 |
| --- | --- | --- | --- | --- |
| **REQ-AI-INT-01** | 对接与协议 | AtlasInfer `v0.2.26` 统一离线 OCI 镜像双核验与双模型制品注册 | P2 | 校验本地镜像 ID + `ORIGIN.json` + `/healthz.version` + 权重/PLE SHA-256；缺失或漂移拒绝发射 |
| **REQ-AI-INT-02** | 对接与协议 | 数据口/管理口双回环分离、加载态与就绪态分层门禁、零明文令牌注入 | P2 | 仅绑定 `127.0.0.1` 双异端口；`ATLASINFER_ADMIN_TOKEN` 经环境变量注入；`/readyz` + `/v1/models` 判路由资格 |
| **REQ-AI-INT-03** | 对接与协议 | OpenAI & Anthropic Coding Agent 扩展字段无损透传与鉴权兼容 | P2 / P3 | `tools`、`thinking`、`chat_template_kwargs`、`x_atlas_final_turn`、`stream_options` 透传无损；兼容无密钥/Bearer/`x-api-key` |
| **REQ-AI-INT-04** | 对接与协议 | 模型驻留三态（`L0_ACTIVE` / `L1_SLEEP` / `L2_UNLOADED`）与 `-t 90` 优雅停机语义 | P2 | 正确识别 `qwen4_exp` `sleep(level=1)→effective_level=2` 与 `409 model_busy`；停机宽限 `≥90s` 防缓存截断 |
| **REQ-AI-DEP-01** | 部署管理 | Linux Blackwell 平台前置预检（复用 `device.py` 与 `atlasinfer-doctor.py` 规则） | P2 | 严格限定单卡 Blackwell `sm_120a` 认证提示；缺项逐项明示原因，同盘 PLE 给出分盘建议 |
| **REQ-AI-DEP-02** | 部署管理 | 双模型 4 档位结构化部署预设 + 多模态 Vision Overlay + 可选 RSI 守护伴随开关 | P2 | Muse 4 档 / Qwen4 4 档一键装配；只读根容器 `--read-only --cap-drop=ALL` + `--disk-kv-gib 32` 默认固化 |
| **REQ-AI-DEP-03** | 部署管理 | 主机缓存自适应配置、目录隔离与只读挂载安全约束 | P2 | 模型目录 `:ro`、缓存目录独立可写且不嵌套（`0700`）；支持 `auto` 与手动 MiB 覆盖 |
| **REQ-AI-DEP-04** | 部署管理 | 受管配置编辑 CAS、声明≠运行值提示与安全重启/销毁闭环 | P2 | Class B 修改标「需重启生效」；销毁/停机未证实退出前保留租约与归属证据 |
| **REQ-AI-OBS-01** | 监控界面 | P4 只读白名单诊断投影（向后兼容 `#249` L04） | P4 | 只读 GET `:18091/v1/status`、无重定向、超时 ≤2s、响应 ≤256 KiB、运行代一致校验、零敏感泄露 |
| **REQ-AI-OBS-02** | 监控界面 | 四大专业运行监控面板（计算与 KV / Cgroup v2 内存 / 存储 I/O 与自愈 / Agent 加速与负载画像） | Phase 2/3 | 消费 `/v1/status` + `/metrics`（40 项指标）+ `/debug/*` + `/v1/rsi/workload-profile` |
| **REQ-AI-OBS-03** | 监控界面 | 运行期健康告警分级、观测窗口重置与脱敏排障包入口 | Phase 2/3 | `swap>0`/`overlaps>0`/`shadow≥64 MiB`/`disk_spill_errors>0` 红警，`degraded_*` 黄警；支持 `POST /admin/metrics/reset` |
| **REQ-AI-OBS-04** | 监控界面 | 网关总览（`#/status`）与用量观测（`#/usage`）跨工作台联动 | Phase 2/3 | `#/status` 硬件条叠加状态与 RSI 待审批角标；`#/usage` 展示缓存命中率与实测 TTFT |
| **REQ-AI-RSI-01** | RSI 控制面 | P4 只读 RSI 状态与负载画像采集（兼容 `DETACHED` 与 `attached` 双态） | P4 | 只读 GET `:18091/v1/rsi/status` 与 `/v1/rsi/workload-profile`，守护进程未启时优雅呈现 `DETACHED` 不报错 |
| **REQ-AI-RSI-02** | RSI 控制面 | 闲时策略配置与标准 `/v1/rsi/policy` 治理（4 档自治模式） | Phase 3 | 通过 `GET/PUT :18091/v1/rsi/policy` 配置 `off`/`observe_only`/`propose_and_approve`/`auto_hot_only`、闲时窗与目标函数 |
| **REQ-AI-RSI-03** | RSI 控制面 | Class A 热参检查/直调与 Class C NVMe 标定/手动可抢占演练 | Phase 3 | 通过 `:18091/admin/runtime-knobs` 查看/重置 11 项热参；支持 `POST /v1/rsi/calibrate-nvme` 与 `POST /v1/rsi/trigger`（实时显示抢占保护状态） |
| **REQ-AI-RSI-04** | RSI 控制面 | 提案审批卡片（证据对照 + 4/4 金丝雀 + 一键批准/拒绝/回滚）与 `CANARY_WATCH` 状态 | Phase 3 | 消费 `/v1/rsi/proposals*`；Class A 批准后零重启热生效并展示 24h 灰度看门狗状态；Class B 批准后转交 P1 维护窗重启 |
| **REQ-AI-RSI-05** | RSI 控制面 | 不可变审计账本时间线（`GET /v1/rsi/ledger`）与回滚历史追溯 | Phase 3 | 展示 `cycle_started`/`cycle_preempted`/`proposal_created`/`proposal_applied_canary`/`canary_auto_rollback`/`proposal_rolled_back` 完整事件流 |
| **REQ-AI-UI-01** | 控制台交互 | `#/local` 本地推理工作台信息架构（向导 + 实例三页签 + 双主题 + 平台感知） | P2→Phase 3 | 融入既有 6 工作台体系，遵循暖炭黑/暖瓷白令牌与 `tabular-nums`，Mac 端自动隐藏 Linux 专属控件 |

---

## 3. 详细需求规格

### 3.1 域 A：AtlasInfer ↔ AtlasFabric 对接与协议契约（`REQ-AI-INT-*`）

#### `REQ-AI-INT-01`：统一离线 OCI 镜像核验与双模型制品注册
1. 强制使用本地已加载 OCI 镜像 ID（`sha256:...`）与 `--pull=never`，禁止隐式联网拉取；启动后校验 `/healthz.version` 与 `/v1/status.build_version`（`0.2.26+0015d7881`）及 `ORIGIN.json` 一致。
2. 支持两类本地制品只读登记（禁止复制或自动下载）：
   - **单文件 v4**：`muse-glimmer-1.5-30b-nvfp4`（`Muse-Glimmer-1.5-30B-NVFP4-ninferall-v4.ninfer`，17.98 GiB）；
   - **双文件 v3 + 外部 PLE**：`qwen4-35b-a3b-nvfp4`（主权重 + 38.15 GiB BF16 n-gram PLE 表）。
3. 发射前执行可读性、魔数（v3/v4）与 SHA-256 核验；缺失或漂移硬阻断发射。

#### `REQ-AI-INT-02`：双回环端口分离、零命令行泄漏鉴权与分层就绪门禁
1. 强制绑定两个互异回环端口（`-p 127.0.0.1:<data>:8080 -p 127.0.0.1:<admin>:8081`）；路由表仅登记数据口，严禁管理口入池。
2. **零明文命令行令牌注入（`v0.2.24+`）**：AtlasFabric 为受管实例自动生成强随机管理令牌并存放在受控凭据目录（权限 `0600`），启动容器时**必须通过环境变量 `-e ATLASINFER_ADMIN_TOKEN=...`**（而不是命令行 `--admin-token` 参数）传入容器；`docker/entrypoint.sh` 通过进程替换 `--config` 注入引擎，确保 `docker inspect` / `ps` 零明文令牌泄漏。
3. **分层就绪**：数据面路由资格严格由 `GET :data/readyz == 200`（`state == "L0_ACTIVE"`）+ `GET :data/v1/models` 包含目标 `model_id` 决定；管理口 `:admin` 失联仅降级监控与 RSI 视图，不得反向熔断路由。

#### `REQ-AI-INT-03`：Coding Agent 双协议无损透传与取消透传
1. **OpenAI（`POST /v1/chat/completions`）**：无损透传 `tools`、`tool_choice`、`parallel_tool_calls`、`chat_template_kwargs`、`stream_options`、`response_format`、`x_atlas_final_turn`，保留 `reasoning_content`、`tool_calls`、`usage.prompt_tokens_details.cached_tokens` 及 `x_atlas_metrics`。
2. **Anthropic（`POST /v1/messages`）**：无损透传 `tools`、`tool_choice`、`thinking`（`enabled` 时强制 `budget_tokens >= 1024`）、`x_atlas_final_turn`，保持 SSE 块序与 `usage.cache_read_input_tokens`。
3. **上游无密钥兼容（关联 #21）**：本地回环无 `--api-key` 时不得向数据口发送伪造 `x-api-key` 占位头；同时透传客户端中止/取消信号至 `POST /v1/requests/:id/cancel`（`v0.2.23+` 实测 `83–120 ms` 回收槽位）。
4. **安全隔离红线**：网关代理转发外部用户流量至 `:8080` 时，**必须剥离外部客户端伪造的 `X-Atlas-Rsi-Probe` 与 `X-Atlas-Admin-Token` 请求头**，防止外部请求绕过负载统计或规避前台抢占信号。

#### `REQ-AI-INT-04`：三态驻留生命周期与安全优雅停机
1. 映射休眠/唤醒/卸载/清缓存至 `:8081/admin/{model/{sleep,wake,unload},cache/evict}`（携带管理令牌）；正确处理 `qwen4_exp` `sleep(level=1) → effective_level=2, state="L2_UNLOADED"` 及忙时 `409 model_busy`。
2. 停机强制 `--stop-timeout 90` / `docker stop -t 90`，未证实容器退出前保留 P1 宿主租约。

---

### 3.2 域 B：推理部署管理需求（`REQ-AI-DEP-*`）

#### `REQ-AI-DEP-01`：Linux Blackwell 前置自检（对齐 `atlasinfer-doctor.py`）
1. 硬前置（红灯阻断）：Linux `x86_64`、Docker Engine + NVIDIA Container Toolkit、单卡 Blackwell `sm_120a`（32 GB 显存，其他代际/多卡标「未认证」拒绝默认发射）、Cgroup v2、P1 GPU 独占租约空闲、本地 OCI 镜像 ID 与制品 SHA-256 校验通过、双回环端口空闲。
2. 强建议项（黄灯提示）：宿主机 `memlock` 上限、Qwen4 `/models` 与 `/cache` 同盘 NVMe 警告（提示同盘竞争 PLE 读尾并建议分盘或使用 RSI Class C NVMe 标定）。

#### `REQ-AI-DEP-02`：双模型 4 档位预设 + Vision Overlay + 可选 RSI 守护伴随
- 提供 Muse 1.5（`balanced` [默认] / `desktop` / `longctx` / `exact` + `ATLASINFER_VISION=1` `overlay` 开关）与 Qwen4-35B（`persistent` [默认] / `desktop` / `memory` / `fixed`）结构化预设卡。
- 强制固化只读安全基线：`--read-only --tmpfs /tmp:rw,nosuid,nodev,size=256m --cap-drop=ALL`、`--disk-kv-gib 32`、`--host-weight-policy evict`、`--memory=24g --memory-swap=24g`、`--ulimit memlock=-1:-1`、Docker `--health-cmd="curl -fsS http://127.0.0.1:8080/readyz"`。
- 提供 **「启用闲时自优化守护（RSI Sidecar）」** 可选开关：启用时引导或托管 `scripts/atlasinfer-rsi daemon`（或 `deploy/systemd/atlasinfer-rsi.service`）绑定该实例缓存目录下的 `<cache_dir>/rsi/control.sock`（权限 `0600`），并共享同一管理令牌。

#### `REQ-AI-DEP-03` & `REQ-AI-DEP-04`：目录隔离、配置 CAS 与重启闭环
- 模型目录 `:ro`、缓存目录独立可写 `0700` 且互不嵌套；主机缓存默认 `auto`（Muse 8 GiB / Qwen4 4 GiB）并回显实测预算。
- **区分 Class A 热参 vs Class B 重启参数**：Class A 参数直接经 `PATCH :8081/admin/runtime-knobs` 零重启生效；仅修改 Class B 拓扑参数（档位、`kv_dtype`、`max_context`、`max_concurrency`、端口、Vision 开关）时标「配置已更新 · 需重启生效」，经优雅排空 + `-t 90` + P1 事务重启生效。

---

### 3.3 域 C：运行监控与可观测界面需求（`REQ-AI-OBS-*`）

#### `REQ-AI-OBS-01`：P4 只读白名单诊断投影（向后兼容 `#249` L04）
- 沿用严格白名单、无重定向、超时 ≤ 2s、上限 ≤ 256 KiB、运行代一致校验与零敏感泄露约束。

#### `REQ-AI-OBS-02`：四大专业运行监控面板（`#/local` →「运行监控」页签）
默认 5s 轮询（失焦暂停），所有数值采用 `tabular-nums`：
1. **计算、并发槽位与 KV 池**：`/v1/status` + `/debug/slots` + `/debug/memory`（驻留态、显存分段条、P0 频率、总活跃 vs 前台活跃请求 `foreground_active_requests`、实时 `idle_seconds`、KV 占用率、热参生效代次 `runtime_knobs_generation` 与已覆盖键列表）。
2. **宿主机内存与 Cgroup v2 安全**：24 GiB Cgroup 水位条、`host_weight_shadow_mib`（零影子红线）、`swap_delta_mib`（零 Swap 红线）、`host_cache_budget_mib` 与 `host_cache_advisory`。
3. **存储 I/O、异步落盘与混沌自愈**：`storage_io_status`（`ok` / `degraded_ple_read_tail` / `degraded_spill_wait` / `degraded_rw_overlap` / `degraded_disk_write_error`）、PLE P50/P99/Max、`spill_sync` / `spill_async` / `spill_read_yields` / `spill_ple_backoffs`、`disk_cache_used_mib / disk_cache_budget_mib` 与 `disk_cache_evictions`、`disk_spill_errors`、`corrupt_disk_images_removed`、`disk_write_backoff_active`、`restore_write_overlaps`。
4. **Coding Agent 加速遥测与零 Prompt 负载画像**：直接读取 `/v1/status` 内的 `specstitch`（含 `hit_rate`）、`tier_restore`、`tool_loop_guarded`，并叠合 `/v1/rsi/workload-profile` 展示并发分布（`c1 / c2_3 / c4_6 / c7_plus`）、输入/输出长度分布、前缀复用率、推测接受率及引擎自动识别的瓶颈信号胶囊（如 `shared_nvme_ple_contention`、`context_overflow_pressure`）。

#### `REQ-AI-OBS-03` & `REQ-AI-OBS-04`：告警分级、窗口重置与跨工作台联动
- **致命红警**：`swap_delta_mib > 0`、`restore_write_overlaps > 0`、`host_weight_shadow_mib >= 64`、`disk_spill_errors > 0`、`storage_io_status` 为 `degraded_rw_overlap` 或 `degraded_disk_write_error`。
- **性能黄警**：`degraded_ple_read_tail` / `degraded_spill_wait`、`host_cache_advisory != "healthy"`、`gpu_pstate_p0_ok == false`、`disk_write_backoff_active == true`。
- 提供 **「重置观测窗口」**（`POST /admin/metrics/reset`）与 **「导出脱敏排障包」**（引导执行 `scripts/atlasinfer-support-bundle.py`）；`#/status` 叠加紧凑状态与待审批提案角标，`#/usage` 关联前缀命中率与 TTFT。

---

### 3.4 域 D：标准 `:8081` RSI 控制面与控制台需求（`REQ-AI-RSI-*`）

> **核心变更（较 `v0.2.21` 初稿大幅简化）**：AtlasFabric **不再需要自建 RSI 搜索器、影子基准或调用 `docker compose` / Python CLI 子进程**。AtlasInfer `v0.2.26` 已在现有管理口 `:8081` 原生聚合完整标准 `/v1/rsi/*` 与 `/admin/runtime-knobs` REST JSON 契约，AtlasFabric 仅需通过统一受控 HTTP 代理将其映射为 `#/local` 的治理与审批界面。

#### `REQ-AI-RSI-01`：双态感知（`DETACHED` vs `attached`）与零污染保障
1. 调用 `GET :18091/v1/rsi/status`：
   - 当宿主机未启动 RSI 守护进程时，引擎返回 `HTTP 200 {"attached": false, "state": "DETACHED"}`；控制台应优雅呈现 **「闲时自优化未启用（只读负载画像已就绪）」** 卡片与一键启用指引（含 `deploy/systemd/atlasinfer-rsi.service` 复制命令），并仍可正常展示 `/v1/rsi/workload-profile` 与 `/admin/runtime-knobs`；
   - 当守护进程已挂载（`attached: true`）时，实时展示状态机态：`IDLE_WAIT` / `PRECHECK` / `BASELINE_MEASURE` / `CANDIDATE_TRIAL` / `NVME_CALIBRATE` / `PREEMPTED` / `CANARY_WATCH`。

#### `REQ-AI-RSI-02`：闲时策略配置与四档自治模式（`GET/PUT /v1/rsi/policy`）
- 控制台表单直接绑定 `/v1/rsi/policy`（写操作经管理令牌代理）：
  - **自治模式（`autonomy_mode`）**：`off`（全关）/ `observe_only`（仅画像+建议）/ **`propose_and_approve`（默认推荐：闲时实测生成提案、人工审批后生效）** / `auto_hot_only`（仅 Class A 热参自动生效 + 24h 看门狗，Class B 永不自动重启）；
  - **闲时窗口**：`idle_window_start` / `idle_window_end`（24h `HH:MM`）、`idle_grace_minutes`（默认 15 分钟连续空闲）、`cooldown_hours`（默认 12h）；
  - **优化目标**：`balanced`（默认）/ `ttft` / `itl_p95` / `throughput`、`min_improvement_pct`（默认 `5.0%`）、`canary_watch_hours`（默认 `24h`）、`reject_cooldown_days`（默认 `14d`）；
  - **Class A 允许子集**：多选开关（严格限定在 11 项 Class A 安全集合内，红线参数永不可选）。

#### `REQ-AI-RSI-03`：Class A 热参直调、Class C NVMe 标定与手动可抢占演练
1. **11 项 Class A 热参即时面板**：读取 `GET /admin/runtime-knobs` 展示 `current`、`baseline`、`bounds` 与 `overridden_keys`，支持高级运维手动修改并提交 `PATCH /admin/runtime-knobs`（事务性 400 错显）或一键 `POST /admin/runtime-knobs/reset` 归零回基线。
2. **Class C NVMe pSLC 拐点标定**：点击 **「标定存储写入拐点」** 调用 `POST /v1/rsi/calibrate-nvme`（默认建议闲时 `--probe-mib 256`），卡片展示 `direct_io_used`、各档（`64/128/256/512 MiB/s`）随机读 P99 曲线与推荐的 `disk_kv_write_mib_s` / `ple_backoff_pause_ms`。
3. **手动可抢占触发**：支持 **「仅诊断演练（`dry_run: true`）」** 与 **「立即执行闲时寻优」**（`POST /v1/rsi/trigger`），并明示「任一真实 Coding Agent 请求到达时将在毫秒级自动中断并还原基线，零打扰」。

#### `REQ-AI-RSI-04`：提案审批卡片、Class A 零重启生效与 24h 灰度看门狗
1. **提案列表与详情**：调用 `GET /v1/rsi/proposals?status=...` 与 `GET /v1/rsi/proposals/{id}`，每张审批卡清晰呈现：
   - 分类徽标：**`Class A · 零重启热生效`**（绿）或 **`Class B · 需闲时重启`**（琥珀）；
   - 负载依据（样本量、前缀复用率、C=1 占比、触发瓶颈信号）；
   - 参数 Diff 表（`from → to`）；
   - 实测证据对照条（基线 vs 候选的 `TPS`、`TTFT P50`、`Gap P99`、**`Canary 4/4` 通过率**、`0 Swap / 0 Overlaps / io=ok` 绿勾）与因果摘要；
   - 动作按钮：**`[立即批准生效]`**（Class A 默认 `apply_timing="immediate"`）、**`[排入下一闲时窗]`**（`apply_timing="next_idle_window"`）、**`[拒绝并冷却 14 天]`**（`POST .../reject`）。
2. **Class A 批准后 24h 灰度态（`CANARY_WATCH`）**：批准后引擎即时热生效并进入 `applied_canary`，详情页置顶展示灰度剩余倒计时、已通过巡检次数及 **`[一键原子回滚]`**（`POST /v1/rsi/proposals/{id}/rollback`）；若 24h 内看门狗检测到 IO 降级/Swap/写错/失败率或 TTFT 尾延迟飙升，引擎自动热回滚，UI 高亮展示 `rolled_back (auto)` 及具体回滚原因。
3. **Class B 批准交接**：若提案 `requires_restart == true`（如高频 `context_length_exceeded` 建议扩容 `max_context` / 切 `longctx`），批准后状态进入 `approved_scheduled`，由 AtlasFabric 经 P1 `host_leases.py` 确认空闲后走 `REQ-AI-DEP-04` 受控重启闭环执行。

#### `REQ-AI-RSI-05`：不可变审计账本时间线
- 消费 `GET /v1/rsi/ledger?limit=100`，按时间倒序展示策略修改、NVMe 标定、周期启动/被前台抢占（含恢复耗时 ms）、提案生成/批准/拒绝/过期、灰度提交、人工回滚与看门狗自动回滚全链路记录。

---

### 3.5 域 E：控制台交互与界面布局规范（`REQ-AI-UI-*`）

沿用 `docs/architecture/o5-webui-workbench-design.md` 既有 6 工作台体系（暖炭黑 `#16130e` / 暖瓷白 `#f5f3ee`、`1280px` 主区、`.af-*` 控件、`tabular-nums`、`Esc` 关抽屉）：

```text
#/local（本地推理工作台，Master-Detail）
├── 顶部：宿主硬件能力态势条（Linux 单卡 Blackwell 型号/显存/Cgroup v2/Toolkit；Mac 仅展示统一内存与 llama.cpp）
├── 左栏：本机受管与存量引擎实例列表
│   ├── [+ 新建本地推理部署] → 右侧抽屉（AtlasInfer v0.2.26 → 双模型 SHA-256 校验 → 4 档位预设卡 → Vision/缓存/RSI 守护开关 → 预检 → 创建）
│   └── 实例行：名称 / 模型 ID / 端口 / 驻留态 / 健康灯（含存储 I/O） / 待审批提案数角标 / 「需重启」徽标
└── 右栏：选中 AtlasInfer 实例详情（3 个子页签）
    ├── [页签 1：概览与生命周期]（P2）
    │   ├── 顶部动作栏：[启动] [优雅停止(-t 90)] [休眠/卸载] [唤醒] [重启生效] [清除缓存]
    │   ├── 身份与制品卡：OCI ID / 真实版本 0.2.26+0015d7881 / 制品 SHA-256 / 只读根与令牌状态 / 运行代 / 宿主租约
    │   └── 结构化参数表单（Class B 需重启参数，CAS 保存）+ Class A 热参快览与重置入口
    ├── [页签 2：运行监控与存储 I/O]（P4 只读摘要 → Phase 2/3 四面板全量）
    │   ├── 顶部栏：采集状态 / metrics_window_id / [立即刷新] [重置观测窗口] / 5s 自动轮询
    │   └── 2×2 卡片网格：[计算与 KV 池] [宿主机内存与 Cgroup v2] [存储 I/O 与自愈] [Agent 加速与零 Prompt 负载画像]
    └── [页签 3：RSI 自优化与审批]（P4 只读画像/状态 → Phase 3 完整控制面）
        ├── 顶部状态条：挂载态（DETACHED / IDLE_WAIT / CANARY_WATCH 等）+ 自治模式切换 + [策略设置] [标定 NVMe] [触发演练]
        ├── 灰度看门狗横幅（仅 CANARY_WATCH 显示）：当前生效提案 + 剩余观察时长 + [一键原子回滚]
        ├── 待审批提案卡片区：Class A/B 徽标 + 参数 Diff + 基线 vs 候选对照条 + 4/4 金丝雀绿勾 + [立即生效] [闲时生效] [拒绝]
        └── 不可变审计账本时间线（GET /v1/rsi/ledger）：事件流 + 已生效历史回滚入口
```

---

## 4. 跨仓契约对齐缺口闭环状态（`v0.2.26` 实核）

| # | 缺口位置 | 状态 | `v0.2.26` 实核结果 |
| --- | --- | --- | --- |
| **G1** | `AtlasInfer` `/debug/config` & RSI 白名单 | **已闭合（`v0.2.22` + `v0.2.25`）** | `/debug/config` 已按 `model_family`（`muse_glimmer`/`qwen4_exp`）动态下发合法 `kv_dtype` 白名单及 `disk_kv_*`；新增 `/admin/runtime-knobs` 暴露 11 项 Class A 无锁热参边界 |
| **G2** | `AtlasInfer` `tools/atlas/rsi/cli.py` 探针与失效矩阵 | **已闭合（`v0.2.22` + `v0.2.26`）** | 就绪探针统一为 `/readyz`；移除失效 `run_p0_matrix.py` 依赖，替换为去混杂负载匹配影子基准 + 4/4 确定性精度金丝雀 |
| **G3** | `AtlasInfer` RSI 硬回归门禁存储 I/O 红线 | **已闭合（`v0.2.22` + `v0.2.26`）** | `verifier.py` 与 `search.py`、`orchestrator.py`（含 24h 看门狗）均强检 `restore_write_overlaps == 0`、`disk_spill_errors == 0`、`swap_delta_mib == 0` 与 `storage_io_status == "ok"` |
| **G4** | `AtlasFabric` Anthropic `/v1/messages` 本地无密钥代理（[#21](https://github.com/vincentlau2046/atlasfabric/issues/21)） | **待 AtlasFabric P2/P3 闭合** | 仅剩唯一待联调跨仓项：确保指向无密钥本地 AtlasInfer 时不发伪造 `x-api-key`，并剥离外部伪造的 `X-Atlas-Rsi-Probe`/`X-Atlas-Admin-Token` 头 |
| **G5** | `AtlasInfer` `/v1/status` 结构化加速与存储汇总 | **已闭合（`v0.2.22`–`v0.2.26`）** | `/v1/status` 已原生输出 `build_version`、`specstitch`（含 `hit_rate`）、`tier_restore`、`tool_loop_guarded`、`disk_cache_*`、`disk_spill_errors`、`corrupt_disk_images_removed`、`runtime_knobs_*`、`foreground_active_requests`、`foreground_request_seq` 与 `idle_seconds` |

---

## 5. 非目标与安全/合规红线

1. **本 PR 范围**：纯需求与接口契约文档，不修改 `packages/**`、`scripts/**`、`package.json`、`CHANGELOG.md` 或 `docs/architecture/af-native-api-contract.md`；不抢占 `#256` 的全局实现线。
2. **绝不自动下载权重或拉取远程镜像**：所有模型制品与离线交付包均由用户就地准备并核验 SHA-256。
3. **零明文令牌与防伪造探针红线**：管理令牌仅通过环境变量注入容器，不出现在 `docker inspect` 命令行；网关代理外部流量前必须剥离 `X-Atlas-Rsi-Probe` / `X-Atlas-Admin-Token` 头。
4. **绝不污染路由健康与脱敏红线**：`:18091` 诊断/RSI 接口失败永不写入路由健康账本；`/v1/rsi/workload-profile` 严格零 Prompt 原文，公开仓 fixture 不夹带真实 GPU UUID、密钥或用户路径。
5. **诚实硬件与验证边界**：当前仅认证 **单卡 NVIDIA Blackwell（RTX 5090 / RTX 5090 D 32 GB，`sm_120a`，Linux x86_64）**；Windows、多 GPU 及其他代际 GPU 不宣称支持。

---

## 6. 关联文档

- [Verified AtlasInfer v0.2.26 接口、遥测、热参、制品与 `/v1/rsi/*` 机器契约](./interface-contract.md)
- [本地推理首期实施方案 v0.2.1](../local-inference-phase-one/plan.md)
- [本地推理双端验收清单](../local-inference-phase-one/acceptance.md)
- [本地推理评审与版本预排台账](../local-inference-phase-one/progress.md)
- [Console 六工作台设计与交互规范](../../architecture/o5-webui-workbench-design.md)

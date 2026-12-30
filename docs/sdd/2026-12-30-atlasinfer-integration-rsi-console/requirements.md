# AtlasInfer v0.2.21 对接、RSI 决策与推理部署/监控界面需求规格

> **文档状态**：需求提案（docs-only，供整体层 `altasfabric-review` 与跨端交接面 `fabric-main` 评审，承接 [#258](https://github.com/vincentlau2046/atlasfabric/pull/258) 确立的「P1 发版后、P2 增量复核前」需求冻结与 Linux 资产登记窗口）。
>
> **AtlasFabric 基线**：`origin/main@b70914f`（`v0.1.69` + [#249](../local-inference-phase-one/plan.md) / [#253](../local-inference-phase-one/progress.md) / [#258](../local-inference-phase-one/acceptance.md)；尊重在途 [#256](https://github.com/vincentlau2046/atlasfabric/pull/256) 对 P1 全局实现线的所有权及 [#257](https://github.com/vincentlau2046/atlasfabric/pull/257) 对外部上游复测台账的记录，本 PR 零代码改动、零版本位变更、不与 #256/#257 产生文件冲突）。
>
> **AtlasInfer 对齐基线**：`AtlasInfer v0.2.21`（[`ae92c1f7e`](https://github.com/vincentlau2046/AtlasInfer/tree/ae92c1f7e)，统一离线 OCI 镜像 `atlasinfer:0.2.21-sm120a`，[完整接口与遥测契约见 interface-contract.md](./interface-contract.md)）。

---

## 1. 背景、口径对齐与边界裁决

### 1.1 为什么需要本需求规格

自 [#249](../local-inference-phase-one/plan.md)（参考 `AtlasInfer v0.2.9`）与 [#257](https://github.com/vincentlau2046/atlasfabric/pull/257)（外部复测 `0.3.0` 快照单模型 Qwen4）以来，`AtlasInfer` 产品线已收敛定型至 **`v0.2.21`**，关键演进直接影响 AtlasFabric 的 **P2（受管引擎）**、**P3（路由资格）**、**P4（只读 RSI）** 以及后续 **Phase 2（全量监控工作台与受控 RSI 决策闭环）** 需求：

1. **统一离线 OCI 交付 + 双主力模型**：同一张 `560 MiB` 离线镜像 `atlasinfer:0.2.21-sm120a`（本地 ID `sha256:5c1db74a9bfc3468dc76098db9477335aa72a4b686559a6f41a16cdd4e01fd7e`）同时承载两款单卡 RTX 5090 D 32 GB 主力模型：
   - **Meta Muse Glimmer 1.5 30B NVFP4**（`muse-glimmer-1.5-30b-nvfp4`，17.98 GiB 单文件 v4，无外部磁盘 PLE 表；`balanced` 档位已完成 EvalPlus HumanEval+ `92.68%` / MBPP+ `76.19%` / BFCL v3 `92.10%` 公开精度认证，相比 `exact` 提速 **3.48×** 零退化；支持 `ATLASINFER_VISION=1` 流式 `overlay` 视觉塔）；
   - **Qwen4-35B-A3B NVFP4**（`qwen4-35b-a3b-nvfp4`，v3 权重 + 40 GiB 外部 `O_DIRECT` PLE 表，低显存高并发强吞吐）。
2. **真实 AtlasFabric 网关多工具并发闭环已跑通**：`AtlasInfer v0.2.21` 已在独立数据根启动真实 `atlasfabric` 网关（`:19200`）完成 OpenAI + Anthropic 混合 `C=6` 并发多轮工具调用（18/18 全过、12/12 合法工具调用、0 卡顿、`SpecStitch` 低并发 100% 命中、高并发自动让步），同时暴露出需要网关端明确保障的协议透传与鉴权要求。
3. **运行期可观测性与存储 I/O 健康遥测大幅扩展**：`:18091` 管理面新增 Cgroup v2 内存账本、零影子页缓存监控、主机缓存自适配建议（`host_cache_advisory`）、脱离页环异步落盘（`--disk-kv-async`）与 PLE `O_DIRECT` 读尾健康状态（`storage_io_status` / `ple_read_p99_ms` / `restore_write_overlaps`）、`SpecStitch` / `Quartet-GDS` / `Anchor KV` / `ToolLoopGuard` 指标及 `/admin/metrics/reset` 窗口重置。
4. **回归门禁 RSI 机制已成型**：AtlasInfer 已提供 `/debug/config`（Tier-1 白名单、枚举/边界与 `requires_restart` 声明）及确定性回归验证契约（`tools/atlas/rsi/`），亟需明确 **AtlasFabric 作为控制面与控制台** 在部署、监控与 RSI 决策闭环中的职责边界与界面交互需求。

### 1.2 与现有 SDD / PR 的口径对齐

| 对齐项 | 现状引用 | 本需求口径（统一事实源） |
| --- | --- | --- |
| AtlasInfer 版本号 | `#249` 引用 `v0.2.9`；`#257` 引用分支构建 `0.3.0` | Linux Blackwell 受管基线统一锚定 **`AtlasInfer v0.2.21`**（`0.2.x` 主线，以镜像内 `ORIGIN.json` + 本地 OCI 镜像 ID 双核验，不依赖底层 `ninfer-serve` 的 `untagged+unknown` 字串）。 |
| Linux 默认与双模型 | `#258` 裁决 Linux 不套用 Mac 4B 限制，采用所选 AtlasInfer 默认模型 | Linux 受管能力包同时支持 **`muse-glimmer-1.5-30b-nvfp4`**（单文件无外置 PLE、64K/C8、已完成公开精度认证、建议作为通用 Coding Agent 默认首选）与 **`qwen4-35b-a3b-nvfp4`**（32K/C8、带 40 GiB PLE 表、高吞吐稀疏 MoE 备选），均以用户本机已校验文件 + SHA-256 登记启动，**禁止自动下载或静默覆盖现有服务**。 |
| 实施分期与闸门 | `#253` 预排 P1=`0.1.70`..P4=`0.1.73`；`#258` 规定 P1 发版后暂停，P2 复核后开工 | **完全遵守既有闸门**：P1（#256）先闭环；本需求中 **P2/P3/P4 项**作为 `#249` 首期实施的增量需求输入；**Phase 2 项**（全量监控四面板、人工审批/受控 RSI 决策闭环与自动回滚执行）排在 P4 只读 RSI 验收之后单独评审排期，不打乱 `0.1.70–0.1.73` 槽位。 |
| 控制台信息架构 | `o5-webui-workbench-design.md` 固定 6 个四字工作台 | **不新增第 7 个顶级侧栏入口**。部署管理、实时监控、RSI 决策全部收口到 **`#/local`（本地推理）** 的实例向导与实例详情子页签中；`#/status`（网关总览）与 `#/usage`（用量观测）仅做轻量态势联动。Mac 端无符合条件的 Linux AtlasInfer 实例时自动隐藏专属面板。 |

### 1.3 双仓职责边界（不重复造轮子）

| 职责域 | AtlasInfer（数据面与引擎侧）拥有 | AtlasFabric（控制面、网关与控制台）拥有 |
| --- | --- | --- |
| 容器与宿主资源仲裁 | 单实例容器内 GPU 计算、24 GiB Cgroup 内零影子加载、异步落盘与不变式自愈 | `device.py` 宿主硬件探测、P1 `host_leases.py` 跨根独占锁与 GPU 租约、Docker 容器启停/标签归属/运行代管理、`-t 90` 优雅停机编排 |
| 协议入口与路由 | 容器内 `:8080` OpenAI `/v1/chat/completions` + Anthropic `/v1/messages` 实现、`SpecStitch` 与工具调用解析 | 统一回环/局域网代理入口（`:9200`）、API Key 鉴权、模型池调度与跨位回退、稳定别名防碰撞、双协议透传与零出站兜底 |
| 监控指标源与展示 | `:8081` 只读遥测源（`/v1/status`、`/metrics`、`/debug/*`）与 `/admin/metrics/reset` 窗口复位 | 有界/防重定向/运行代校验的采集适配器、结构化告警判定、时序轮询与控制台可视化（不把管理口诊断写坏路由健康账本） |
| RSI 决策与执行 | `/debug/config` 参数白名单与边界、确定性精度/内存/存储回归判据契约 | 完整 RSI 决策状态机、P1 独占试跑窗口仲裁、复用 AF 既有云端/池凭据调用外部 Advisor/Verifier（零明文密钥配置）、审批交互、受控重启试跑、原子配置账本与一键回滚 |

---

## 2. 需求总览与分期追踪矩阵

编号采用 `REQ-AI-<域>-<序号>`，明确区分**首期承接（P2/P3/P4）**与**二期扩展（Phase 2）**：

| 需求 ID | 所属域 | 需求摘要 | 目标阶段 | 核心验收判据 |
| --- | --- | --- | --- | --- |
| **REQ-AI-INT-01** | 对接与协议 | AtlasInfer `v0.2.21` 统一离线 OCI 镜像身份双核验与双模型制品注册 | P2 | 校验本地镜像 ID + `ORIGIN.json` + 权重/PLE 文件 SHA-256；缺失或漂移拒绝发射 |
| **REQ-AI-INT-02** | 对接与协议 | 数据口/管理口双回环分离、加载态与就绪态分层门禁 | P2 | 仅绑定 `127.0.0.1` 双异端口；`/readyz` + `/v1/models` 判定路由资格，管理口失联仅降级诊断 |
| **REQ-AI-INT-03** | 对接与协议 | OpenAI & Anthropic Coding Agent 扩展字段无损透传与鉴权兼容 | P2 / P3 | `tools`、`thinking`、`chat_template_kwargs`、`x_atlas_final_turn`、`stream_options` 透传无损；兼容无密钥/Bearer/`x-api-key` |
| **REQ-AI-INT-04** | 对接与协议 | 模型驻留三态（`L0_ACTIVE` / `L1_SLEEP` / `L2_UNLOADED`）与 `-t 90` 优雅停机语义 | P2 | 正确识别 `qwen4_exp` `sleep(level=1)→effective_level=2` 与 `409 model_busy`；停机宽限 `≥90s` 防缓存截断 |
| **REQ-AI-DEP-01** | 部署管理 | Linux Blackwell 平台前置预检（驱动/Toolkit/Cgroup v2/memlock/NVMe 分盘建议） | P2 | 复用 P1 `device.py` 统一投影；缺项逐项明示原因，阻断不合规发射 |
| **REQ-AI-DEP-02** | 部署管理 | 双模型 4 档位结构化部署预设 + 多模态 Vision Overlay 开关 | P2 | Muse（`balanced`/`desktop`/`longctx`/`exact` + Vision）与 Qwen4（`persistent`/`desktop`/`memory`/`fixed`）一键装配，零手写长 argv |
| **REQ-AI-DEP-03** | 部署管理 | 主机缓存自适应配置、目录隔离与只读挂载安全约束 | P2 | 模型目录 `:ro`、缓存目录独立可写且不嵌套（`0700`）；支持 `auto` 与手动 MiB 覆盖；同盘检测给出分盘提示 |
| **REQ-AI-DEP-04** | 部署管理 | 受管配置编辑 CAS、声明≠运行值提示与安全重启/销毁闭环 | P2 | 修改参数不中断在途流，实例标「需重启生效」；销毁/停机未证实退出前保留租约与归属证据 |
| **REQ-AI-OBS-01** | 监控界面 | P4 只读白名单诊断投影（向后兼容 `#249` L04） | P4 | 只读 GET `:18091/v1/status`、无重定向、超时 ≤2s、响应 ≤256 KiB、运行代一致校验、零敏感泄露 |
| **REQ-AI-OBS-02** | 监控界面 | 四大专业运行监控面板（计算与 KV / Cgroup v2 内存 / 存储 I/O 与异步落盘 / Agent 加速遥测） | Phase 2 | 消费 `/v1/status` + `/metrics` + `/debug/{memory,slots,cache}`，覆盖全部关键不变量与告警阈值 |
| **REQ-AI-OBS-03** | 监控界面 | 运行期健康告警分级与观测窗口重置（`POST /admin/metrics/reset`） | Phase 2 | `swap>0`/`overlaps>0`/`shadow≥64 MiB` 红警，`degraded_*`/`host_cache_advisory!=healthy` 黄警；支持手动重置窗口并显示 `metrics_window_id` |
| **REQ-AI-OBS-04** | 监控界面 | 网关总览（`#/status`）与用量观测（`#/usage`）跨工作台联动 | Phase 2 | `#/status` 硬件条叠加降级徽标；`#/usage` 关联 `x_atlas_metrics` 展示前缀缓存命中率与 TTFT 分布 |
| **REQ-AI-RSI-01** | RSI 决策 | P4 只读 RSI 快照采集与缺省/失联/错代防串 | P4 | 严格零写操作、零后台推理、诊断失败不污染路由健康账本 |
| **REQ-AI-RSI-02** | RSI 决策 | 受控 RSI 决策状态机、P1 独占试跑租约与防业务抢占门禁 | Phase 2 | 试跑必须先获 P1 GPU 独占租约且活跃请求为 0；试跑期间优雅排空/隔离，不劫持用户会话 |
| **REQ-AI-RSI-03** | RSI 决策 | 策略诊断 Advisor（本地/云端可插拔）与 Tier-1 参数白名单强校验 | Phase 2 | 复用 AF 已有模型池/云端 Profile 发起诊断（零独立密钥）；严格拦截白名单外或越界变更 |
| **REQ-AI-RSI-04** | RSI 决策 | 多维硬回归门禁（精度 + 内存安全 + 存储 I/O + 可选外部语义裁判）与自动回滚 | Phase 2 | 任一硬门禁失败（`exit 11`）或无收益（`exit 10`）自动恢复 `best_known_config` 并重启复验就绪 |
| **REQ-AI-RSI-05** | RSI 决策 | 不可变实验账本、配置差异审批与一键手动回滚 | Phase 2 | 追加写 JSONL 账本记录快照/假设/变更/结果/版本；原子替换 `best_known_config.json`；人工确认后方可执行重启试跑 |
| **REQ-AI-UI-01** | 控制台交互 | `#/local` 本地推理工作台信息架构（向导 + 实例三页签 + 双主题 + 平台感知） | P2→Phase 2 | 融入现有 6 工作台体系，遵循暖炭黑/暖瓷白令牌与 `tabular-nums`，Mac 端自动隐藏 Linux 专属控件 |

---

## 3. 详细需求规格

### 3.1 域 A：AtlasInfer ↔ AtlasFabric 对接与协议契约（`REQ-AI-INT-*`）

#### `REQ-AI-INT-01`：统一离线 OCI 镜像双核验与双模型制品注册
- **背景**：AtlasInfer 通过离线 `docker save/load` 交付统一 `sm_120a` 镜像（不含权重），且底层二进制自报 `ninfer-serve untagged+unknown`。
- **需求**：
  1. AtlasFabric Linux 受管适配器必须按**本地 OCI 镜像 ID（`sha256:...`）**或固定 tag 结合容器/镜像元数据核验镜像身份，**启动容器时强制附带 `--pull=never`**，禁止隐式拉取远程镜像。
  2. 注册本地模型资产时，支持两类制品清单结构（均只读引用用户本机已有路径，不复制权重）：
     - **单文件 v4 制品**（如 `muse-glimmer-1.5-30b-nvfp4`：`Muse-Glimmer-1.5-30B-NVFP4-ninferall-v4.ninfer`）；
     - **双文件 v3 + 外部 PLE 表制品**（如 `qwen4-35b-a3b-nvfp4`：`qwen4-35b-a3b-nvfp4.ninfer` + `Qwen4-35B-A3B-ngram-table-BF16-ninfer-v3.ninfer`）。
  3. 发射前对登记的制品路径执行可读性、非空与 SHA-256 校验（支持复用模型目录下的 `artifact_manifest.json` 快速核验或全量摘要核验）；任一文件缺失、权限不可读或摘要漂移时，**硬阻断发射**并给出具体缺项与修复指引。

#### `REQ-AI-INT-02`：双回环端口分离与分层就绪门禁
- **需求**：
  1. 每个受管 AtlasInfer 容器必须绑定**两个互异的本机回环端口**（`-p 127.0.0.1:<data>:8080 -p 127.0.0.1:<admin>:8081`），禁止监听 `0.0.0.0` 或对外暴露管理口；路由表只登记数据口，严禁将管理口加入任何上游路由或模型池候选。
  2. 数据面就绪门禁须同时满足：
     - `GET http://127.0.0.1:<data>/readyz` 返回 HTTP `200` 且 `status == "ready"`、`state == "L0_ACTIVE"`（加载期间 AtlasInfer 对非 `/healthz` 路由返回 `503 model_loading`，网关应归类为 `LOADING` 而非故障）；
     - `GET http://127.0.0.1:<data>/v1/models` 返回的 `data[].id` 包含声明的目标 `model_id`。
  3. 管理面探测失败（如 `:18091` 超时或返回非 200）**仅将诊断视图标记为降级（`collection_state = "degraded"`）**，不得反向触发数据面熔断或将已就绪的模型踢出路由池（严格承接 `#249` L02/L04 裁决）。

#### `REQ-AI-INT-03`：Coding Agent 双协议无损透传与鉴权兼容
- **背景**：AtlasInfer 在 Coding Agent 场景依赖多轮结构化工具调用、思考块控制与 `SpecStitch` 尾轮提示；实测发现网关代理层的字段裁剪或鉴权头错配会直接破坏代理体验（参见未关闭 [Issue #21](https://github.com/vincentlau2046/atlasfabric/issues/21)）。
- **需求**：
  1. **OpenAI 路径（`POST /v1/chat/completions`）**：网关直连与池路由代理必须无损透传请求体中的 `tools`、`tool_choice`、`parallel_tool_calls`、`chat_template_kwargs`（含 `enable_thinking`）、`stream_options`（含 `include_usage`）、`response_format`（含 strict `json_schema`）及扩展提示 **`x_atlas_final_turn`**（布尔，用于指示 SpecStitch 跳过尾轮后台预缝合），并在不破坏 OpenAI 客户端兼容的前提下保留响应中的 `reasoning_content`、`tool_calls`、`usage.prompt_tokens_details.cached_tokens` 及可选 **`x_atlas_metrics`**。
  2. **Anthropic 路径（`POST /v1/messages`）**：无损透传 `tools`、`tool_choice`、`thinking`（`{type: "disabled"}` 或 `{type: "enabled", budget_tokens >= 1024}`，注意 AtlasInfer 强制要求 `budget_tokens >= 1024`）及扩展提示 `x_atlas_final_turn`；SSE 流式响应必须保持 `content_block_start/delta/stop`（含 `thinking_delta`、`input_json_delta`、`text_delta`）与 `message_stop` 原序，且保留 `usage.cache_read_input_tokens`。
  3. **上游鉴权头策略**：指向本地 AtlasInfer 受管实例时，`credential_ref` 默认为空（回环免上游密钥，网关入口仍强制执行 AF 自身 `sk-af-*` 鉴权）；若本地容器显式配置了 `--api-key`，AtlasInfer 同时接受 `Authorization: Bearer` 与 `x-api-key`，网关须按配置正确注入且不得向无密钥上游发送空占位密钥。

#### `REQ-AI-INT-04`：三态驻留生命周期与安全优雅停机
- **需求**：
  1. 映射 AtlasFabric 控制台的「休眠释放 / 唤醒 / 卸载」操作至 AtlasInfer 管理口（仅对当前运行代匹配的受管实例生效）：
     - `POST /admin/model/sleep`（body `{"level": 1}`）：注意 **`Qwen4ExpForCausalLM` 不支持原地 L1 挂起**，接口会返回 `200` 且 `effective_level: 2, state: "L2_UNLOADED"`（全量释放 100% 显存但容器保活）；AtlasFabric 必须按返回的真实 `state` 更新运行账本，不得假定所有模型都停留在 `L1_SLEEP`。
     - 存在活跃请求时，AtlasInfer 返回 `HTTP 409 {"code": "model_busy"}`；网关与 UI 须清晰提示「当前有在途推理请求，请稍后或先排空」，不得强制 `kill -9`。
     - `POST /admin/model/wake` 恢复至 `L0_ACTIVE`（并重新等待 `/readyz == 200` 方可恢复路由资格）。
     - `POST /admin/model/unload` 释放权重至 `L2_UNLOADED`；`POST /admin/cache/evict`（`{"tier": "vram"|"ram"|"nvme"|"all"}`）支持维护态手动清缓存。
  2. **优雅停机硬约束**：停止 AtlasInfer 容器时，Docker 停止宽限期必须设置为 **`--stop-timeout 90` / `docker stop -t 90`**（覆盖内存中 ≤2 GiB 未刷盘上下文镜像的安全持久化）；禁止以短超时（如默认 10s）直接 `SIGKILL` 正在刷盘的实例。停机未证实容器退出前，保持 P1 宿主租约与运行账本，标记待回收（承接 `#249` K03/L03）。

---

### 3.2 域 B：推理部署管理需求（`REQ-AI-DEP-*`）

#### `REQ-AI-DEP-01`：Linux Blackwell 部署前自检（复用 P1 `device.py`）
- **需求**：在 `#/local` 部署向导与 `POST /admin/engines/<id>/start` 预检阶段，统一消费 P1 宿主事实投影，逐项核查并展示绿/黄/红状态：
  1. **硬前置（红灯阻断发射）**：Linux `x86_64`、Docker Engine 可达且当前用户有权限、NVIDIA Container Toolkit 可用、目标单卡为兼容架构（当前实测认证为 Blackwell `sm_120a` / CC `12.0` 32 GB 显存，其他架构标「未实测」并拒绝默认推荐）、宿主机支持 Cgroup v2、目标 GPU 未被 P1 宿主租约或其他活跃进程占用、本地 OCI 镜像 ID 存在、目标模型/PLE 制品文件可读且 SHA-256 匹配、数据/管理双回环端口空闲。
  2. **强建议项（黄灯提示可确认继续）**：容器内存限额（默认 `--memory=24g --memory-swap=24g`，低内存宿主机提示降低主机缓存上限）、`--ulimit memlock=-1:-1` 权限可用性、**缓存目录与模型/PLE 目录所在块设备是否同盘**（当部署 `qwen4-35b-a3b-nvfp4` 且 `/models` 与 `/cache` 位于同一块消费级 NVMe 时，提示连续写入可能触发 SSD 内部 GC 抬高 PLE 读尾延迟，建议分盘挂载）。

#### `REQ-AI-DEP-02`：双模型 4 档位结构化预设与 Vision Overlay 开关
- **需求**：在 `#/local` 新建/编辑 AtlasInfer 受管部署时，提供**模型家族 × 预设档位卡片选择**（后端按固定模板生成容器参数，不允许自由拼接任意 shell 命令），各档位精确映射到经过验证的 `v0.2.21` 参数组合：

| 模型家族 | 预设档位 | 定位与适用场景 | 关键固化参数（详见 `interface-contract.md`） | 显存 / 并发 / 上下文 |
| --- | --- | --- | --- | --- |
| **Muse Glimmer 1.5 30B NVFP4**（单文件 17.98 GiB） | **`balanced`（推荐默认）** | 本地生产默认：EvalPlus/BFCL 与 `exact` 持平、吞吐 3.48× | 原生 W4A4 + `int8` KV + DFlash2(7) + 8-gram + 异步落盘 + `quartet-cost-aware` | ~26.0 GiB / 8 路 / 64K |
| | **`desktop`** | 单用户 Coding Agent（Claude Code/Codex）低并发加速 | 同 `balanced` + `--think-stitch tool-gap-spec`（ATEM `to=self` 预缝合） | ~26.0 GiB / 8 路 / 64K |
| | **`longctx`** | 整仓长上下文分析与多文件审查 | 原生 W4A4 + `k8v4` KV + DFlash2(7) + 8-gram + 异步落盘 | ~24.5 GiB / 4 路 / 128K |
| | **`exact`** | 严格贪心数值回归标定 | `--nvfp4-w4a16` + `bf16` KV + `--draft-gemv-order` | ~20.6 GiB / 1 路 / 32K |
| **Qwen4-35B-A3B NVFP4**（v3 + 40 GiB PLE） | **`persistent`（推荐默认）** | 高并发持久化路由默认 | `rk8v4` KV + `quartet-cost-aware` + 异步落盘（PLE 三档自适应限流） | ~24–26 GiB / 8 路 / 32K |
| | **`desktop`** | 单用户低并发 Coding Agent | 同 `persistent` + `--spec mtp --draft-tokens 4 --lookup-ngram 8 --think-stitch tool-gap-spec` | ~25–27 GiB / 8 路 / 32K |
| | **`memory`** | 无跨重启需求、零写盘竞争 | 无磁盘落盘 + 主机缓存 + 显存前缀树 | ~24–26 GiB / 8 路 / 32K |
| | **`fixed`** | 比特级贪心复现核验（高级/排障） | `--qwen4-fixed-rows --resting-state-codec fp32 --decode-rounds-per-prefill 32` | 单请求轮转 / 32K |

- **多模态视觉开关（仅 Muse 1.5）**：提供 `启用视觉输入（ATLASINFER_VISION）` 复选框（默认关闭）及驻留模式下拉（默认 **`overlay`**，流式主机内存加载，仅增 ~268 MiB 显存；备选 `resident` / `cpu` / `auto`）。

#### `REQ-AI-DEP-03`：主机缓存、目录隔离与容器运行安全基线
- **需求**：
  1. 容器发射必须强制固化安全运行参数：`--user <uid>:<gid>`（非 root）、`--gpus device=<gpu_id>`（单卡显式绑定，禁用 `--gpus all`）、`--ulimit memlock=-1:-1`、`--shm-size=1g`、`--memory=24g --memory-swap=24g`（可配置上限，但强制 `memory-swap == memory` 以禁止容器使用 Swap）、`--host-weight-policy evict`（零影子页缓存）。
  2. 模型目录强制只读挂载（`readonly`）；缓存目录为实例独立可写目录（权限 `0700`），启动前强校验 `cache` 与 `models` 互不包含且非根目录 `/`。
  3. **主机缓存配置**：默认 `auto`（Muse 默认上限 `8192 MiB` / 预留 `8192 MiB`，Qwen4 默认上限 `4096 MiB` / 预留 `6144 MiB`），允许高级表单手动指定正整数 MiB 或覆盖上限；容器启动后，UI 必须回显引擎实际解析的 `host_cache_budget_mib` 与 `host_cache_advisory`。
  4. **容器标签归属（对齐 P1）**：为受管容器写入不可变归属标签（`af.managed=true`、`af.root_id`、`af.deployment_id`、`af.runtime_generation`、`af.config_fingerprint`），严禁触碰无匹配标签的外部容器或遗留 NInfer 容器。

#### `REQ-AI-DEP-04`：配置变更 CAS 与「声明≠运行值」安全重启流
- **需求**：
  1. 沿用 `LocalWorkbench.tsx` 既有域级 CAS 契约：修改档位、端口、主机缓存、Vision 开关、后台写盘限速（`--disk-kv-write-mib-s`）等参数后，保存仅更新 `engines.json`（不中断在途推理流），若实例处于运行态，列表项与详情顶栏立即显示 **「配置已更新 · 需重启生效」** 徽标与差异摘要。
  2. 提供显式 **「优雅重启生效」** 动作：按顺序执行「撤出新路由流量 → 等待活跃请求排空或提示超时 → `docker stop -t 90` 刷盘退出 → 核验容器退出与释放 → 沿用 P1 预留-核验-提交事务以新运行代拉起 → 等待 `/readyz` + `/v1/models` 就绪 → 恢复路由资格」。

---

### 3.3 域 C：运行监控与可观测界面需求（`REQ-AI-OBS-*`）

#### `REQ-AI-OBS-01`：P4 只读白名单诊断投影（首期必达，兼容 `#249` L04）
- **需求**：
  1. 网关提供原生只读诊断接口（具体路径于实现期按 `af-native-api-contract.md` 规程登载，沿用本机管理鉴权与 `Cache-Control: no-store`）。
  2. 采集适配器按登记的 `deployment_id` + 当前 `runtime_generation` 查找固定回环管理端口，仅发 `GET /v1/status`（超时 ≤ 2s、响应体上限 ≤ 256 KiB、禁用 HTTP 重定向）。
  3. P4 首期输出严格执行白名单（`deployment_id`、`runtime_generation`、`observed_at`、`collection_state`、`reason_code`、`engine_version`、`runtime_state`、`served_model`、`queue_depth`），额外字段按未核实忽略，绝不透传原始路径、密钥或调试堆栈；错代、超时、非 200、JSON 损坏各自返回明确 `reason_code`。

#### `REQ-AI-OBS-02`：Phase 2 四大专业监控面板（`#/local` 实例详情 →「运行监控」页签）
- **需求**：在 P4 只读白名单验证稳定后，Phase 2 扩展采集适配器以只读方式聚合 `:18091` 的 `/v1/status`、`/metrics`（Prometheus 文本解析）以及 `/debug/{memory,slots,cache}`，在 `#/local` 实例详情页提供 **4 张结构化监控卡片**（所有数值采用 `tabular-nums`，默认 5s 轮询，页面失焦自动暂停）：

| 面板 | 关键指标来源（`:18091`） | 展示内容与用户价值 |
| --- | --- | --- |
| **1. 计算、并发槽位与 KV 池** | `/v1/status` + `/debug/slots` + `/debug/memory` | 驻留态徽标（`L0_ACTIVE`/`L1_SLEEP`/`L2_UNLOADED`/`LOADING`）、GPU 显存分段条（权重 / 已用 / 可用 `atlas_vram_slab_bytes`）、P0 频率健康（`gpu_pstate_p0_ok`）、活跃/预填/解码/排队/驻留槽位数、KV 池利用率（`kv_pool_utilization_pct`、`kv_dtype`、`max_context`）、Prefill 让步步数（`prefill_stall_events`）与缓存驱逐计数（`cache_thrash_evictions`） |
| **2. 宿主机内存与 Cgroup v2 安全** | `/v1/status` + `/debug/memory` + `/metrics` | 24 GiB Cgroup 水位条（`cgroup_current` / `anon` / `anon_peak` / `file` / `limit`）、**零影子页缓存检验**（`host_weight_shadow_mib` 与峰值）、**零 Swap 检验**（`swap_delta_mib`）、主机缓存实际预算与健康建议（`host_cache_budget_mib`、`host_cache_advisory`: `healthy`/`tight`/`undersized`、`sync_wait_lower_bound_mib`） |
| **3. 存储 I/O 与脱离页环异步落盘** | `/v1/status` + `/metrics` | 综合状态徽标 **`storage_io_status`**（`ok` / `degraded_ple_read_tail` / `degraded_spill_wait` / `degraded_rw_overlap`）、PLE `O_DIRECT` 解码读延迟 P50/P99/Max（ms，仅 Qwen4 类外置 PLE 模型高亮）、同步写盘阻塞次数与最大耗时（`spill_sync_count` / `spill_sync_wait_ms_max`）、异步落盘计数（`spill_async_count`）、写盘向恢复读让路次数（`spill_read_yields`）、磁盘恢复读次数/峰值与**读写重叠数**（`restore_write_overlaps`） |
| **4. Coding Agent 加速遥测** | `/metrics` + `/debug/cache` | **SpecStitch 漏斗**（`queued` → `completed` → `hits` / `preempted` / `skipped_final_turn` / `miss` 按 `prefix_mismatch`·`evicted`·`not_ready` 拆分，计算实时命中率）、**Quartet-GDS 分层恢复**（`vram`/`ram`/`nvme` 恢复次数、`recompute_avoided_tokens`、`collapse_protected`）、**Anchor KV**（`pages_used/total`、升降级计数）、**ToolLoopGuard** 拦截计数 |

#### `REQ-AI-OBS-03`：异常分级告警与观测窗口重置
- **需求**：
  1. 监控面板与实例列表徽标按统一规则渲染健康级别（**全部纯展示，严禁基于告警自动改写路由或强杀容器**）：
     - **致命红警（Critical）**：`swap_delta_mib > 0`、`restore_write_overlaps > 0`、`host_weight_shadow_mib >= 64`、`storage_io_status == "degraded_rw_overlap"`。
     - **性能黄警（Warning）**：`storage_io_status` 为 `degraded_ple_read_tail`（PLE P99 > 25 ms）或 `degraded_spill_wait`（同步等待 > 500 ms）、`host_cache_advisory != "healthy"`、`gpu_pstate_p0_ok == false`、`spill_sync_count > 0`。
     - **降级灰警（Degraded）**：管理口超时/不可达/运行代不匹配（此时保持上次最后已知时间戳并显示原因码，不显示误导性的 0 值）。
  2. 提供 **「重置观测窗口」** 操作按钮（受本机管理写门保护），调用管理口 `POST /admin/metrics/reset` 清零存储 I/O 与延迟分位窗口，并在面板顶部展示当前单调递增的 `metrics_window_id`，便于运维在切换负载或排查 SSD 干扰前后获得干净窗口。

#### `REQ-AI-OBS-04`：跨工作台轻量联动（`#/status` 与 `#/usage`）
- **需求**：
  1. **`#/status`（网关总览）**：在 Linux 硬件态势条旁展示当前活跃 AtlasInfer 实例的紧凑状态胶囊（模型名、档位、显存占用、存储 I/O 健康灯），有红/黄警时可一键跳转至 `#/local` 对应实例的「运行监控」页签。
  2. **`#/usage`（用量观测）**：当请求经由本地 AtlasInfer 完成且响应携带前缀命中信息（`cached_tokens` / `cache_read_input_tokens` 或 `x_atlas_metrics`）时，在物理模型统计表（`by_model`）中准确计入缓存命中率与实测 TTFT，不引入额外外部依赖。

---

### 3.4 域 D：RSI 决策控制面与控制台需求（`REQ-AI-RSI-*`）

> **分期原则**：严格遵守 `#249` 裁决——**P4 仅交付只读 RSI 诊断采集（`REQ-AI-RSI-01`）**；涉及诊断提案、试跑、外部裁判、应用配置与自动回滚的完整决策闭环（`REQ-AI-RSI-02` 至 `REQ-AI-RSI-05`）纳入 **Phase 2**，经单独设计评审后实施。

#### `REQ-AI-RSI-01`：P4 只读 RSI 诊断基线（零副作用）
- **需求**：见 `REQ-AI-OBS-01` 与 `#249` L04；确保诊断采集本身**零写操作、零后台推理、零容器修改**，并能将 `deployment_id`、`runtime_generation`、配置修订号与运行状态一致呈现。

#### `REQ-AI-RSI-02`：受控 RSI 决策状态机与独占试跑窗口仲裁
- **背景**：AtlasInfer 的 Tier-1 可调参数在 `/debug/config` 中均声明为 `requires_restart: true`（修改必须重启容器生效），因此 RSI 试跑不能与用户生产 Coding Agent 并发抢占同一张 GPU。
- **需求**：AtlasFabric 控制面实现确定性、可中断、可审计的 RSI 状态机：

```text
IDLE
  ──(1. 采集基线快照 + 窗口重置)──▶ COLLECTING
  ──(2. Advisor 瓶颈诊断与单步变更提案)──▶ PROPOSAL_READY
  ──(3. 人工审批确认 / 获准维护窗口)──▶ ACQUIRING_LEASE (P1 host_leases 独占 GPU 窗口，要求活跃请求=0)
  ──(4. 基线快测 → 变更重启容器 → 候选快测)──▶ EVALUATING
        ├─ 硬回归门禁失败 (exit 11) ──▶ ROLLING_BACK ──▶ BLOCKED (恢复 best_known_config + 验证就绪)
        ├─ 未达改善阈值 (exit 10)   ──▶ ROLLING_BACK ──▶ NO_IMPROVEMENT (恢复 best_known_config + 验证就绪)
        └─ 全部门禁通过且达标 (exit 0) ─▶ COMMITTING  ──▶ COMMITTED (原子写入 best_known_config + 记账)
```

- **防劫持红线**：
  1. 进入 `ACQUIRING_LEASE` 前必须检查目标部署 `active_requests == 0` 且 `queued_requests == 0`，并经由 P1 宿主锁申请试跑维护租约；若存在活跃用户会话或被其他根占用，**直接拒绝启动试跑**并提示原因，绝不强断用户推理流。
  2. 试跑期间将该部署的路由状态标记为 `MAINTENANCE_RSI`（禁止正常池流量进入试跑中的候选容器；允许外部池按既有策略兜底）。
  3. 任一步骤异常（容器启动超时、崩溃、OOM、评测脚本报错 `exit 2`）必须进入确定性 `finally` 回滚路径，拉回 `previous_best_config` 并核验 `/readyz == 200` 后再释放维护态。

#### `REQ-AI-RSI-03`：诊断 Advisor 路由与 Tier-1 白名单强校验
- **需求**：
  1. **目标函数可选**：支持用户选择本轮优化目标——`itl_p95`（交互流畅度优先，默认）、`ttft`（多轮首字延迟优先）、`throughput`（高并发聚合吞吐优先）。
  2. **Advisor 来源可插拔且复用 AF 凭据**：
     - **本地自诊断（默认）**：向当前运行中的本地 AtlasInfer 数据口发起严格 `json_schema` 约束请求，输出 `{bottleneck, hypothesis, changes, expected_delta}`；
     - **云端/池 Advisor（可选）**：直接选择 AtlasFabric `#/cloud` 或 `#/pools` 中已配置好的外部 Provider / Model Pool（例如高推理能力云端模型），**严禁在 RSI 配置中重新输入或明文存储第三方 API Key**。
  3. **强白名单与动态边界校验**：控制面同时读取 AtlasInfer `:18091/debug/config` 暴露的 `tunables` 元数据与 AF 侧硬编码安全上限，取**交集**作为本轮合法修改域：
     - 每次迭代仅允许提出**最小单步/小幅补丁**，且自动将最近 5 轮被拒绝的实验记录喂给 Advisor 防止原地打转；
     - 严禁修改端口、挂载路径、镜像 ID、Cgroup 内存限制、鉴权密钥、模型文件路径或任意自由 argv；
     - 任何未在白名单内、类型非法或越界的参数提案在 `PROPOSAL_READY` 前即被 fail-closed 拦截。

#### `REQ-AI-RSI-04`：多维硬回归门禁与可选外部语义裁判
- **需求**：候选配置重启就绪并完成标准化短评测（`rsi-fast` 或等价隔离测试套件，运行前后自动调用 `POST /admin/metrics/reset` 隔离观察窗口）后，控制面执行两级裁判，**任一硬门禁失败即一票否决（`exit 11: regression_blocked`）**：
  1. **确定性硬回归门禁（全部必过）**：
     - 基础用例通过门禁：`candidate.pass == true`；
     - 精度退化红线：长上下文精准复制/编辑率（`needle_copy_edit.exact_copy_edit_rate`）下降不超过 `0.02`；代码生成 `pass@1` 下降不超过 `0.02`；
     - 宿主机内存安全红线：`swap_delta_mib == 0`、`host_weight_shadow_mib < 64.0 MiB`；
     - **存储 I/O 安全红线（`v0.2.21` 必须新增入 RSI 门禁）**：`restore_write_overlaps == 0`、`storage_io_status == "ok"`（避免为了局部吞吐把同盘 PLE 读尾或写盘重叠打爆）。
  2. **可选外部语义裁判（Semantic-Diff Verifier）**：允许用户绑定一个独立于被测模型的 AF 云端 Provider/Pool（OpenAI 或 Anthropic 协议），抽样审计候选输出是否存在推理死循环、截断或工具调用 JSON Schema 漂移；裁判返回 `approved: false` 即触发否决回滚。
  3. **有效收益阈值（防噪声抖动）**：全部门禁通过后，仅当目标指标相对基线显著改善（`lower_is_better` 下降 > 1%，或 `throughput` 上升 > 1%）才判 `exit 0: improved` 并提交；否则判 `exit 10: no_improvement_rolled_back` 并自动回滚。

#### `REQ-AI-RSI-05`：不可变审计账本、审批流与一键手动回滚
- **需求**：
  1. **追加写审计账本**：在实例数据目录维护 append-only JSONL 实验账本（每条记录含 `timestamp_utc`、`trial_id`、`deployment_id`、`runtime_generation_before/after`、`artifact_manifest` 摘要、`objective`、`advisor_source`、`bottleneck`、`hypothesis`、`candidate_changes`、`previous_config`、`baseline_metrics`、`candidate_metrics`、`regression_reasons`、`external_verifier`、`decision`、`rolled_back`）。
  2. **原子最优配置快照**：维护原子写入的 `best_known_config.json`（临时文件写完后 `rename` 替换），确保异常断电不损坏配置。
  3. **默认 Human-in-the-Loop 审批**：Phase 2 首发默认采用 **「诊断生成提案 → 人工审阅 Diff 与假设 → 点击批准执行试跑」** 模式（不默认开启无人值守自动重启）；后续如需无人值守定时窗口，须另行显式开启并限定单次最大迭代数（`max_iters <= 3`）与时间窗。
  4. **一键手动回滚**：无论最新配置是人工确认还是自动提交，用户在历史账本中可随时点击 **「回滚至上一已验证配置」**，复用 `REQ-AI-DEP-04` 的优雅重启流恢复并追加一条 `action: "rollback"` 账本记录。

---

### 3.5 域 E：控制台交互与界面布局规范（`REQ-AI-UI-*`）

#### `REQ-AI-UI-01`：`#/local` 本地推理工作台扩展方案
遵循 `docs/architecture/o5-webui-workbench-design.md` 既有视觉与布局约束（暖炭黑 `#16130e` / 暖瓷白 `#f5f3ee` 双主题、主内容区 `1280px`、标准 `.af-*` 控件、`tabular-nums`、`Esc` 关闭抽屉、不新增第 7 顶级菜单）：

```text
#/local（本地推理工作台，Master-Detail）
├── 顶部：宿主硬件能力态势条（Linux NVIDIA 型号/显存/Cgroup v2/Toolkit 状态；Mac 仅展示统一内存与 llama.cpp）
├── 左栏：本机受管与存量引擎实例列表
│   ├── [+ 新建本地推理部署] → 右侧抽屉（平台过滤能力包 → 选择 AtlasInfer → 模型家族与资产 SHA-256 校验 → 4 档位预设卡 → 端口/缓存/Vision 配置 → 预检结果 → 创建）
│   └── 实例行：名称 / 模型 served name / 端口 / 驻留态徽标 / 健康灯（含存储 I/O 告警）/ 「需重启」徽标
└── 右栏：选中 AtlasInfer 实例详情（3 个子页签；非 AtlasInfer 或 Mac 实例仅保留通用页签）
    ├── [页签 1：概览与生命周期]（P2）
    │   ├── 顶部动作栏：[启动] [优雅停止(-t 90)] [休眠/卸载] [唤醒] [重启生效] [清除缓存]
    │   ├── 身份与制品卡：OCI 镜像 ID / ORIGIN 版本 / 模型文件与 SHA-256 状态 / 运行代 / 宿主租约状态
    │   └── 结构化参数表单：档位预设、数据/管理回环端口、主机缓存（auto/手动）、Vision Overlay 开关、高级参数折叠（CAS 保存）
    ├── [页签 2：运行监控与存储 I/O]（P4 只读摘要 → Phase 2 四面板全量）
    │   ├── 顶部栏：采集状态 / 观测窗口 metrics_window_id / [立即刷新] [重置观测窗口] / 5s 自动轮询开关
    │   └── 2×2 卡片网格：[计算与 KV 池] [宿主机内存与 Cgroup v2] [存储 I/O 与异步落盘] [Coding Agent 加速遥测]
    └── [页签 3：RSI 调优决策]（P4 只读快照入口 → Phase 2 完整控制台）
        ├── 顶部控制条：优化目标选择（ITL P95 / TTFT / 吞吐）、Advisor 选择（本地 / AF 云端池）、外部语义裁判开关、[采集并生成提案]
        ├── 当前提案审批卡：识别瓶颈标签 + 假设说明 + 参数 Diff 表（当前值 → 建议值 + requires_restart 徽标）+ [批准并隔离试跑] [忽略提案]
        ├── 试跑执行进度与门禁回执：状态机步进条 + 基线 vs 候选指标对照表 + 5 项硬回归门禁绿/红勾选（含外部裁判意见）
        └── 历史实验账本表：时间 / 目标 / 变更摘要 / 收益 Δ / 裁决结果（已提交 / 回归拦截 / 无收益回滚）/ [回滚至此配置]
```

---

## 4. 跨仓契约对齐缺口（实施前须双方同步闭合）

基于对 `AtlasInfer v0.2.21` 与 `AtlasFabric v0.1.69` 源码的逐行核对，识别出以下 **5 项真实契约缺口**，需在 P2 / Phase 2 实现前由两仓协同闭合（诚实披露，不隐瞒）：

| # | 缺口位置 | 当前真实代码状态 | 建议协同修复方案 |
| --- | --- | --- | --- |
| **G1** | `AtlasInfer` `/debug/config` & `tools/atlas/rsi/advisor.py` | `kv_dtype` 白名单目前为 `["nvfp4", "rk4v4", "rk8v4", "fp8", "bf16"]`，**尚未包含 Muse 1.5 的 `int8` 与 `k8v4`**，也未暴露 `disk_kv_write_mib_s` | AtlasInfer 补齐按模型族过滤的合法 `kv_dtype` 枚举（含 `int8`/`k8v4`）及 `disk_kv_write_mib_s`，并让 `/debug/config` 动态返回当前模型实际支持的枚举子集 |
| **G2** | `AtlasInfer` `tools/atlas/rsi/cli.py` | `_restart_container_with_config()` 仍探测 `/health/ready` 并直接调用 `docker compose`；而 `http_server.cpp` 实际路由为 `/readyz`、`/healthz`、`/health` | RSI 编排统一归 AtlasFabric 控制面（通过受管 Docker 生命周期 + `/readyz` 探针），AtlasInfer 侧同步修正 CLI 探针路径为 `/readyz` |
| **G3** | `AtlasInfer` `tools/atlas/rsi/verifier.py` | 当前硬回归门禁检查了 `swap_delta_mib` 与 `host_weight_shadow_mib`，**尚未纳入 `v0.2.20` 新增的 `restore_write_overlaps == 0` 与 `storage_io_status == "ok"`** | 在双方 RSI 门禁契约中同步加入存储 I/O 红线（`restore_write_overlaps == 0` 且 `storage_io_status == "ok"`） |
| **G4** | `AtlasFabric` Anthropic 代理鉴权（[Issue #21](https://github.com/vincentlau2046/atlasfabric/issues/21)） | 网关转发 `/v1/messages` 时鉴权头处理与外部上游存在已知限制；本地无密钥上游需确保不发送无效 `x-api-key` | P2/P3 联调时将本地 AtlasInfer 的 Anthropic `/v1/messages`（含流式、工具调用与 `thinking`）纳入必跑回归用例 |
| **G5** | `AtlasInfer` `/v1/status` 缺少 `specstitch` 汇总对象 | `docs/muse-glimmer-deployment.md` 提及在 `/v1/status` 查看 `specstitch`，但当前 `atlas_admin_http.cpp` 仅在 Prometheus `/metrics` 暴露 `atlas_specstitch_*` 计数器 | Phase 2 监控适配器同时抓取 `/v1/status` 与 `/metrics`；或由 AtlasInfer 在 `/v1/status` 补充只读摘要字段后简化抓取 |

---

## 5. 非目标与安全/合规红线

1. **本 PR 范围**：纯需求与接口契约文档，不修改 `packages/**`、`scripts/**`、`package.json`、`CHANGELOG.md` 或 `docs/architecture/af-native-api-contract.md`；不抢占 `#256` 的全局实现线。
2. **绝不自动下载权重或拉取远程镜像**：所有模型权重、PLE 表与离线 OCI 归档均由用户通过受控渠道就地准备并校验 SHA-256。
3. **绝不越权或跨根干扰**：所有受管启停、优雅停机、RSI 维护窗口必须走 P1 `host_leases.py` 宿主锁与容器归属标签校验；不得向未知进程或外部容器发信号。
4. **绝不污染路由健康与脱敏红线**：管理口诊断（`:18091`）失败永不写入路由健康账本；公开仓 fixture 与测试数据严格脱敏，不得写入真实 GPU UUID、API 密钥、用户本地路径或敏感提示词原文。
5. **不承诺未实测平台**：当前 Linux AtlasInfer 实测范围限定为单卡 RTX 5090 D（`sm_120a`）Ubuntu Linux；Windows、多 GPU 并行与非 Blackwell 架构暂列后续扩展，不在 P2 宣称支持。

---

## 6. 关联文档

- [Verified AtlasInfer v0.2.21 接口、遥测、制品与 RSI 机器契约](./interface-contract.md)
- [本地推理首期实施方案 v0.2.1](../local-inference-phase-one/plan.md)
- [本地推理双端验收清单](../local-inference-phase-one/acceptance.md)
- [本地推理评审与版本预排台账](../local-inference-phase-one/progress.md)
- [Console 六工作台设计与交互规范](../../architecture/o5-webui-workbench-design.md)

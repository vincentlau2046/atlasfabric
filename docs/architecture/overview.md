# AtlasFabric 项目架构

现状基线为 `main@3e98d08`，对应产品版本 `0.1.68`。分层表描述当前实现的落点和后续守护边界。具体协议、配置与发布行为以各域契约和验收为准。

AtlasFabric 是一个有状态推理网关和一套随包交付的控制台。应用通过统一接口调用本地或远程模型。操作者可以管理本机实例、配置云端接入与路由策略，并核对一次请求的实际落点和结果。Mac、Linux 使用同一产品和版本，各自管理在本机的配置、引擎、模型资产和运行状态。

## 自底向上的六层

从 L0 到 L5 读。L1 是宿主平台分叉点。L2 到 L5 使用统一契约，延续同一套网关、推理入口和管理体验。

| 层 | 责任 | 当前源码落点与演进边界 |
| --- | --- | --- |
| **L5 接口与体验** | OpenAI Chat、Anthropic Messages、无状态 Responses 客户端入口，控制台、CLI、管理 API | [server.py](../../packages/product/gateway/atlasfabric_gateway/server.py) 注册 HTTP 路由；[控制台](../../packages/console/src/workbenches) 提供六个工作台；[启动器](../../packages/product/bin/atlasfabric.cjs) 提供 CLI。接口层维护请求形状、响应、错误与权限边界，消费服务结果。 |
| **L4 网关应用服务** | 推理请求执行、配置与安全、云端与引擎管理、诊断、升级 | `make_server` 组装 Python 网关；[直连推理](../../packages/product/gateway/atlasfabric_gateway/server.py) 和[池推理](../../packages/product/gateway/atlasfabric_gateway/pools_http.py) 在同一进程执行。管理职责按域由 `*_handlers` 承担，升级通过 [Node 任务链](../../packages/product/bin/upgrade-executor.cjs) 执行。 |
| **L3 模型与路由策略** | 模型身份与发现、直连寻址、候选资格、模型池、失败规则与回退预算 | [pools.py](../../packages/product/gateway/atlasfabric_gateway/pools.py) 提供池选择与尝试策略，[cloud_handlers.py](../../packages/product/gateway/atlasfabric_gateway/cloud_handlers.py) 承载当前直连解析，[pools_http.py](../../packages/product/gateway/atlasfabric_gateway/pools_http.py) 组装发现与预览。后续用明确的目标和候选证据表达能力、就绪及决策理由。 |
| **L2 引擎、上游与协议适配** | 本地引擎能力与就绪、外部端点与云端 provider、协议转换和 HTTP 传输 | [engines.py](../../packages/product/gateway/atlasfabric_gateway/engines.py)、[packs.py](../../packages/product/gateway/atlasfabric_gateway/packs.py)、[cloud.py](../../packages/product/gateway/atlasfabric_gateway/cloud.py)、[proxy.py](../../packages/product/gateway/atlasfabric_gateway/proxy.py) 及协议转换模块。适配层提供目标地址、协议和状态证据，向上报告有界的传输结果。 |
| **L1 平台与隔离** | 识别宿主运行环境，核对设备与资源，管理本机实例、进程或容器边界 | [运行时选择](../../packages/product/bin/lib.cjs)、[device.py](../../packages/product/gateway/atlasfabric_gateway/device.py)、[locking.py](../../packages/product/gateway/atlasfabric_gateway/locking.py) 和 `engines.py` 中的本机执行代码。当前分 **Mac**、**Linux** 两支，Windows 暂列在 Linux 分支的未来扩展。 |
| **L0 宿主资源与资产** | CPU、加速设备、内存、文件系统、模型资产和产品可写数据 | 记录根、资源与资产归属。安装目录、每个实例的可写数据和用户模型库分别管理。模型权重原地引用，用户资产保全随升级和回退验收。参见[配置与模型库边界](slot-12-config.md)。 |

这些层是代码依赖和责任边界。现有进程、包和目录维持产品当前布局。网关的启动组装点负责连接具体实现。上层依赖平台、目标和状态契约；平台适配、协议转换和候选策略可以独立于 HTTP Handler 和 UI 验证。

## 平台分叉收在 L1

| 分支 | 当前范围 | 对上层提供 |
| --- | --- | --- |
| **Mac** | macOS arm64，平台资源以 Apple Silicon、统一内存、原生进程为主。真实本机推理试点拟验证 llama.cpp/Metal。 | 宿主能力和可用资源，实例与进程身份，运行状态和拒绝理由。 |
| **Linux** | Linux x86_64，平台资源可包含 NVIDIA GPU、显存、进程或容器。真实本机推理试点拟验证符合设备和模型条件的 AtlasInfer。 | 同一组能力、资源、身份与状态契约。GPU、驱动、容器及模型兼容性由底层提供证据。 |
| **↳ Windows（未来扩展）** | 在架构规划中暂归 Linux 分支，等明确 Windows 运行时、进程与设备适配后再细分和独立验收。 | 产品当前发布范围为 Mac 和 Linux。未来 Windows 沿用上层契约，并单独证明运行与交付能力。 |

L1 提供平台事实，L2 返回引擎、端点与模型能力的事实，L3 层据此决策，L4 负责操作。当前部署选项按宿主 OS 和 GPU 在场情况推荐引擎。后续由网关结合任务类别和模型兼容证据输出默认技术栈建议，UI 使用同一结果。安装或推荐缺少设备、引擎或资产证据时，应保留未知和原因。现有部署只在确认后变更。

## 网关里的主要业务边界

### 网关与协议

网关负责入口鉴权、捕获配置与目标、调用适配器、流式响应和请求记账。当前 Chat、Messages、无状态 Responses 经 `/v1/*` 分派。Responses 需要客户端随请求携带上下文，非空 `previous_response_id` 返回 400。`/pool/<name>/v1/*` 当前直接提供 Chat、Messages 和 Models 入口。协议转换的源码在 [translate.py](../../packages/product/gateway/atlasfabric_gateway/translate.py)、[anthropic_reverse.py](../../packages/product/gateway/atlasfabric_gateway/anthropic_reverse.py) 与 [responses.py](../../packages/product/gateway/atlasfabric_gateway/responses.py)。

入站承担解析和响应形状，出站适配承担上游协议、超时、连接和传输错误。根据失败证据决定是否继续尝试属于推理编排与路由策略。已提交的流式响应遵守既有不回放边界。历史 OpenAPI 也包含 Embedding 和 Rerank，AF 现有推理入口的注册范围以 `server.py` 为准，两类端点分别进入后续实现和验收。

### 云端接入与外部上游

云端 provider 域持有厂商、启用模型、别名与访问方式；[cloud.py](../../packages/product/gateway/atlasfabric_gateway/cloud.py) 管理其配置写口，[oauth.py](../../packages/product/gateway/atlasfabric_gateway/oauth.py) 与 [quota.py](../../packages/product/gateway/atlasfabric_gateway/quota.py) 提供账号和余量状态。外部上游域由 [profiles 与 bindings](../../packages/product/gateway/atlasfabric_gateway/config.py) 形成有效连接。两类来源可以参与直连和模型池，分别保留自身的配置所有权。连接可探测性、模型启用和路由是否入选各自有明确状态；凭据解析留在网关，路由视图与控制台仅消费授权后的状态。详细规则见 [provider 契约](providers-contract.md)。

### 直连与路由池

直连解析沿用现有裸名、默认远程源和显式来源寻址语义。模型池按候选优先级、协议、位置、健康与冷却状态选择目标，按池策略决定本地和远程的回退范围。路由解释和 dry-run 复用选择规则并保持只读。路由稳定性的目标是让模型发现、预览和真实执行在相同配置及健康证据下给出可解释的结果，同时在账本中保留真实尝试。两种入口的既有寻址、凭据、错误和流式行为分别有回归判据。参见 [路由契约](slot-11-routing.md)与 [AF 池 API](af-native-api-contract.md)。

### 本地推理

本地推理由 L1 提供平台和资源事实，L2 管理引擎适配和目标模型就绪，L3 将可用模型纳入直连或候选，L4 负责安装、启动、停止、恢复与排查。当前已具备进程/Docker 生命周期、能力包、健康采样和本地工作台。后续优先补齐多根归属、设备仲裁、目标模型级就绪和真实制品适配。AtlasInfer 双端口属于 L2，拟议 RSI 只读入口属于 L4 诊断与 L5 实例详情。LLM、Embedding、Rerank 分别声明兼容性。具体顺序与真机范围随[本地推理独立评审](https://github.com/vincentlau2046/atlasfabric/pull/249)收敛。

## 跨层守护

| 边界 | 长期约束 | 现有锚点 |
| --- | --- | --- |
| **配置与安全** | 配置通过各域写口和修订号变更。分清声明、运行和观察代。密钥由服务端解析，管理操作及遥测按既有访问边界与脱敏规则处理。 | [配置生效矩阵](config-domain-effect-matrix.md)、[原生 API 契约](af-native-api-contract.md)、[security_handlers.py](../../packages/product/gateway/atlasfabric_gateway/security_handlers.py) |
| **身份与资源** | 分清产品进程、部署实例、引擎运行代和模型别名。启停与回收核对归属，资源未知和模型未就绪要可区分。新受管实例的身份校验覆盖仍可操作该实例的既有入口。 | [网关实例锁](../../packages/product/gateway/atlasfabric_gateway/locking.py)、[本地生命周期](../../packages/product/gateway/atlasfabric_gateway/engines.py) |
| **状态与可观测** | 网关账本是实际请求与结果的证据。探针、池预览、真实探测和实际请求分别标注；前端展示事实和观察时间。云账号余量、池冷却与引擎健康有各自语义。 | [requestlog.py](../../packages/product/gateway/atlasfabric_gateway/requestlog.py)、[observability.py](../../packages/product/gateway/atlasfabric_gateway/observability.py)、[指标字典](metrics-dictionary.md) |
| **构建与交付** | 同一 npm 产品包含启动器、网关、控制台和平台运行时。引擎及模型资产各自校验来源与兼容性。双端验收相同 tar 层散列，发布任务校验并发布指定原件。回退同时验证旧包、旧配置和实际请求。 | [构建](../../scripts/build-product.mjs)、[平台验收](e2e-platform-split.md)、[发布工作流](../../.github/workflows/publish.yml) |

## 后续如何演进

1. **从平台事实和运行身份开始。** 用 Mac 与 Linux 两条本地推理链验证统一的能力、隔离和就绪契约，保留各平台的设备与运行实测。现有角色和写口继续在用，补齐新受管实例在历史入口、异常恢复和回退上的保护。
2. **收紧网关与各域的接面。** 随真实需求明确直连与池共用的目标信息、配置代、传输结果、审计字段及现有例外。云端域负责来源与凭据，路由域负责选择与回退，网关负责执行。以协议和行为回归证明改动。
3. **增量守护并准备扩展。** 评审新增反向依赖、配置写口、资产写入和证据口径；用已有静态检查、协议测试、产品制品双端验收逐项固化。Windows 在运行时、安装、进程、设备和双端协作范围明确后单独提案。

新增改动先标明层和责任域，再记录输入/输出、状态写者、失败与恢复行为以及验收证据。迁移或拆分沿用 [迁前审视规则](migration-review.md) 和 [双机协同机制](../dual-machine-collaboration.md)。API 合同按 [冻结 OpenAPI](../../api-spec/openapi.yaml) 与 [原生 API 契约](af-native-api-contract.md) 对应维护。

# AtlasFabric 本地推理首期实施方案

评审稿 v0.1 · AtlasFabric `origin/main@3e98d0880301bdfd9b41bd4c02f871ccaca8e883`（两端已核对，线上发布基线 v0.1.68）。InferFabric 行为参照 `v7.12.47`，AtlasInfer 适配参照 `v0.2.9`，最终验证以实际引擎构建、镜像摘要和模型资产为准。[双端验收清单](acceptance.md)

**实施门**　Linux `altasfabric-review` 审整体层，Mac `fabric-main` 审跨端交接面。两端必须对同一方案版本出具结论，阻塞项关闭并记录裁决后才能开始实现。本文的路线、形状和验收项均为建议。当前证据为静态审视与历史记录。

## 1. 首期走通的用户路径

用户在同一 AtlasFabric 版本的本地推理页看到**网关所在主机**的能力，按 LLM、Embedding、Rerank 查看可用或待验证的栈及原因；引用原有模型库；选择经过验证的本机部署；启动后看到实例归属、模型加载和可路由状态；用稳定别名发起普通与 SSE 文本请求，核对落点。Linux 的 AtlasInfer 实例详情增加只读 RSI 采集入口。Mac/Linux 各自保有本机配置根、引擎身份、缓存和运行记录。

**首期签收范围建议**　Mac arm64 用经校验的本机 `llama-server`（Metal、聊天 GGUF），Linux x86_64 用经验证的 AtlasInfer OCI（单张受支持的 NVIDIA Blackwell 卡和兼容模型）。保留已有 NInfer、自管容器、外部 upstream 和云端路径。Embedding、Rerank 首期交付独立能力分类、兼容原因和候选过滤的数据契约。两类可用推理端点建议分别进入后续切片并单独真机签收。若评审要求同批交付，先确认具体模型、端点形状和两端签收窗口，再把清单 E01/E02 升为首期必过项。

## 2. 六层现状与首期补齐

以下链接锁定评审基点。文件可跨层承担职责，表中按本轮用例标明边界和优先补齐点。

| 层 | 已具备 | 尚混在一起或缺失 | 首期补齐 |
| --- | --- | --- | --- |
| L0 宿主与资产 | 启动器按平台选 runtime，显式 `--root` 优先于环境和默认根；既有 Docker 挂载 realpath 检查及只读参数；A07 双根导入演练覆盖模型库保留。[运行时与根](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/bin/lib.cjs#L138) · [挂载启动](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/engines.py#L644) · [A07 现有测试](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/tests/test_a07_dual_root_drill.py) | 资产来自 argv、卷或能力包声明；静态容量预检和实际运行资源是两套事实。A07 验证导入隔离，尚需实证两个活跃引擎的资源隔离。 | 以已验证的本机资产引用登记模型格式、版本或摘要及只读策略。运行缓存和日志归当前实例。升级、撤回和卸载只处置本实例受管文件。 |
| L1 平台与隔离 | `device.host_profile` 已分 Mac 统一内存和 Linux NVIDIA；进程运行有 PID、端口、spec 指纹，生命周期有互斥，Docker 已记录容器 ID。[主机画像](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/device.py#L143) · [生命周期状态](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/engines.py#L249) | 部署选项仍另查 OS/arch/NVIDIA，能力包有自己的探测；Docker classify、stop、reconcile 按 `af-<engine_id>` 名寻址，`gpu_role` 转为 `--gpus all`。实例内互斥无法覆盖两个根对同一张卡的并发。[部署选项](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/deploy_wizard.py#L70) · [容器归属](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/engines.py#L545) | 给新增受管部署提供统一主机事实、持久实例身份和运行代。按 GPU UUID 或宿主统一内存重负载预算取得跨根独占租约。用进程启动身份或容器 ID/归属标签复核启停、回收和对账；未知时保留归属未明状态。 |
| L2 引擎与上游 | 能力包编译进现有 `engines.json`，进程/Docker 共用生命周期。云与已有外部服务经配置、协议桥与 transport 接入。目录中有 NInfer override 和 Mac 合成占位。[安装桥](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/engine_handlers.py#L461) · [目录](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/packs_catalog.json) · [传输](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/proxy.py#L404) | `EngineManager` 同时做执行、容器命令、健康和记录；通用容器只有一组端口映射，健康检查接收 200 即 healthy，未验证实际模型身份。Mac 占位目录项无需重命名成正式包。[容器发射与健康](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/engines.py#L625) | 复用同一个 manager，对新增受管引擎添加窄适配。Mac 校验 `llama-server`、Metal 与模型参数。Linux AtlasInfer 使用镜像摘要、指定 GPU、两个明确的回环端口和受管卷。探活、引擎/模型就绪和实际模型名分别取证。 |
| L3 模型能力与路由 | `select_pool` 已按候选优先级、协议、位置、fresh health 和冷却决策；运行时有尝试账本与预算；dry-run 复用选择器。[候选视图与选择](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/pools.py#L108) · [尝试执行](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/pools.py#L818) | 当前本机候选按 `models` 字符串反查引擎，候选能力默认支持两种协议的既有桥接；`RequestRequirements` 只描述协议和视觉。dry-run 还有池与配置分段读取、候选视图回读的口径差异。[dry-run](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/pools_http.py#L663) | 受管候选显式对齐别名、部署实例、served name、能力和就绪证据。新路径按任务过滤并用同代输入驱动预览和实发。存量候选沿用既有解析、排序和回退规则。 |
| L4 网关应用服务 | `make_server` 有组装入口和 handler mixin；配置走 CAS，推理有锁内捕获配置、流式提交约束；已有只读七域诊断、生命周期与升级任务。[配置写口](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/config.py#L118) · [推理入口](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/server.py#L1768) · [诊断读面](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/docs/architecture/af-native-api-contract.md) | mixin 依赖同一个 Handler 与 deps；引擎安装 worker/HTTP 编排相邻。直连和池在推理编排与传输映射上有交叠。实例级 RSI 读面缺失。 | 在现有服务里收口新增受管生命周期与模型就绪，并增加独立的 RSI 读用例。保持已有配置写口和数据面语义。存量大 handler 拆分留到有对等用例后。 |
| L5 接口与体验 | `LocalWorkbench` 消费部署选项及 engines/packs 接口；网关已有 Chat、Messages、Responses 分派和路由池入口。[本地工作台](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/console/src/workbenches/LocalWorkbench.tsx#L72) · [推理分派](https://github.com/vincentlau2046/atlasfabric/blob/3e98d08/packages/product/gateway/atlasfabric_gateway/server.py#L118) | UI 自己再按平台字段筛目录。IF 冻结 OpenAPI 有 Embedding/Rerank 条目，AF 现行入口未注册对应数据面；实例详情缺 RSI 功能与证据。 | 现有本地页消费后端同源的兼容原因和状态，按受管实例显示 RSI。App 只展示建议和状态，生命周期继续由网关完成。Embedding/Rerank 可用标记随各自端点实测上架。 |

**继承 IF 的行为**　保留按任务选栈、显式模型启停、资源不足有理由、既有外部运行实例先识别、模型仓原地引用和失败可恢复的习惯。IF 已有运行适配、资源账本与 llama.cpp 能力参数可用作参照。AF 沿用自己的生命周期、配置 CAS 和打包链。[IF 资源账本](https://github.com/vincentlau2046/InferFabric/blob/v7.12.47/inferfabric/platform/resource.py) · [IF llama.cpp 适配](https://github.com/vincentlau2046/InferFabric/blob/v7.12.47/inferfabric/engine_adapter/llama_cpp.py)

**迁前审视回填建议**

| 原条目 | 本期处置 |
| --- | --- |
| A01/A05/A06/A09 | 保留单 npm 产品、现有工作台和平台验收。新增引擎真实用例单独留证，保留历史发布结论。 |
| A02/A03 | 保留推理及池契约、现有写入语义。若新增 AF 管理 API，登载原生契约并复验双向检测。Embedding/Rerank 数据面单独过契约评审。 |
| A07/A08 | 纳入两活跃根、同名但不同所有者、设备冲突、现有配置保真、只读模型、失败回退与停机对账。 |
| A12 | Mac Metal 与 AtlasInfer 是新增真实适配。既有 NInfer 和能力包桥作为兼容基线。MLX、vLLM/SGLang 新包继续为候选。 |
| A04/A10/A11 | 本切片保留壳生命周期和测试依赖版本，执行相关现有门禁。 |

## 3. 四段实施与开工顺序

所有工作归同一全局实现线，由两端确认单一主写端。每段先写能复现缺口的测试，再补到绿。建议分提交评审，版本按实际合入序分配。

| 段 | 实施落点 | 完成门与失败处理 |
| --- | --- | --- |
| P1 平台事实、身份与资源 | `device.py` 汇聚宿主事实；`deploy_wizard.py` 和 `packs.py` 接同一事实快照。保留原有 API 字段，加建议理由和事实时间。复用 `EngineManager` 互斥与存储，在新增受管路径引入实例/运行代及宿主租约。 | K02–K06。禁止未确认归属的停、删或回收；双根争用至多一方获准；启动失败仅清本次持有的进程/容器和租约。 |
| P2 两端真实引擎 | 能力包继续走 `manifest → engines.json → EngineManager`。Mac 使用用户已提供且版本受控的 llama-server；Linux 固定 AtlasInfer OCI 摘要、只读权重和白名单参数，分开数据与管理口。验证真实模型名、运行代和采集新鲜度。 | M01–M03/L01–L03，K06–K08。启动前检查制品、资产、端口、驱动、设备；失败保存可读原因和有界日志。安装和启动阶段分别回传实际完成状态。 |
| P3 绑定、路由与工作台 | 在运行投影增加受管候选的任务、部署及模型身份；在同一配置快照派生选择与预览。保留原有本地/云/配置来源。控制台显示后端原因、加入池和实际路由记录。 | K07–K11。未就绪、过期、任务不匹配不吸流量；云回退仅显式允许；响应提交后守既有不重放边界。 |
| P4 RSI 与守护 | 从本地实例详情读取登记 AtlasInfer 实例的只读采集结果。允许状态/指标中定义的字段，绑定运行代，回环、无重定向、有体积/时间限制。最后加受管路径的依赖与行为增量门禁。 | L04、K12。失败显示未知或 stale。参数应用、试跑、自动调优、裁判、正式回退改动另行评审。 |

## 4. 写口、配置与停止条件

| 对象 | 写口与兼容 |
| --- | --- |
| 网关根、安装版本 | 启动器沿用根和版本解析。每次验收使用独立根和端口。制品身份与引擎身份分别记录。 |
| 引擎声明、能力包与池 | 用现有配置 CAS 与能力包事务。建议可选的受管元数据由适配构建并保留存量字段。先明确旧版处理新字段及卸掉能力包时的依赖拒绝，再冻结持久形状。 |
| 运行账本及资源租约 | 仍由生命周期管理器写。提案采用宿主级锁协调同用户两根，跨用户或外部编排缺失统一所有权时，以现场占用证据和拒绝策略保守处理。租约串行化按设备/资源域，标签及运行代与账本对账后才回收。宿主锁路径、权限、锁顺序、旧容器治理及误删防线作为评审必决项。 |
| 模型资产与缓存 | 用户资产只读引用。首期用预置本机资产。每个实例的可写缓存另归可写根。发布、备份、清理和回退都保留用户资产。 |
| 路由与诊断记录 | 路由保留现有请求/尝试写口，记录配置修订与实际目标。RSI 为只读投影，仅访问已登记固定管理口。浏览器只读网关响应，禁止任意地址或任意调试调用。 |

建议就绪证据至少携带实例、运行代、目标模型/任务、时间及原因，并区分未安装、已声明、进程已起、加载中、模型就绪、状态未知/过期、归属冲突。可路由由策略从该证据计算。兼容矩阵区分已验证、可选未验证、不兼容，以及缺证据。默认值只写入用户确认的新建配置。

**回退与停止条件**　旧容器所有权未核实、占用未知、无法取得隔离硬件窗口、制品/模型/驱动无法定位、AtlasInfer 双口/readiness 与所选镜像不一致，均停止对应受管切片。保留既有网关和配置。首期优先只在隔离实例试装。验证回退时先撤开新候选并排空，再经确认停止该运行代，按已验证的备份恢复旧制品与旧配置，在旧环境验业务探针。若旧版无法读取扩展配置，用变更前快照恢复，用户资产保持原地。任何生产切换另行安排。

## 5. 请求两端裁决

1. **交付范围**　推荐首期验双端 LLM 与 Linux 只读 RSI，Embedding/Rerank 先完成兼容分类和能力防串。备选是纳入一个真实 Embedding 端点，代价是增加端点、模型和双端门禁。
2. **运行时策略**　推荐复用生命周期并按受管适配扩展，存量先并存。备选是先做 AtlasInfer 外部 upstream，能更快验证协议，隔离、启动和 RSI 首期目标仍需后续补齐。
3. **Mac 审议**　确认现场资产/二进制交接、版本与旧配置回退、根/端口/进程身份、UI/API 诊断的含义。
4. **Linux 审议**　确认 OCI 摘要与 GPU 资源模型、部署/管理口隔离、租约崩溃恢复、模型级就绪、RSI 读取字段与失败语义。
5. **共同签核**　确认新增受管与旧容器并存的收口方式，确认何时进入实现及单一主写端。任一阻塞反馈改变范围、安全边界或验收判据时，对更新后的同一版本重新出结论。

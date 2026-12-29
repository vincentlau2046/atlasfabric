# AtlasFabric 本地推理首期实施方案

方案 **v0.2.1，待双端增量复核**。架构与评审基线为 `origin/main@088888da6699e404d9211f3c35dcb2e1ec853a03`，对应 [PR #250 项目架构](../../architecture/overview.md)。功能现状对照 AF `v0.1.68`、InferFabric `v7.12.47`，AtlasInfer 适配参照 `v0.2.9`。最终支持以所选制品和模型实测为准。[双端验收](acceptance.md) · [裁决台账](progress.md)

**实施门**　Linux `altasfabric-review` 审整体层，Mac `fabric-main` 审跨端交接面。v0.1 两端已同意范围与运行时策略，v0.2.1 的接口、安全及验收增量须对同一 SHA 复核。关闭阻塞、落裁决并确定唯一主写端后，才认领全局实现线。本文中的测试尚未执行。

## 1. 首期用户路径与范围裁决

用户在本地推理页看到网关宿主能力、任务类别和缺项原因。用本机已有资产创建受管部署，启动后看到归属、加载、模型就绪及可路由状态。用稳定别名经网关发普通与 SSE 文本请求，核对实际落点。Linux AtlasInfer 实例详情提供只读 RSI。两端安装同版本同制品，各自管理本机资源与状态。

| 裁决 | v0.2 范围 |
| --- | --- |
| 双端真实 LLM | Mac arm64 用已登记的原生 llama-server、Metal 与聊天 GGUF。Linux x86_64 用固定 OCI 摘要的 AtlasInfer、单张已获准的兼容 Blackwell 卡与模型。**两端默认模型不同**（2026-12-29 用户裁决）：Mac 以算力效率优先，默认仅使用约 4B 参数的当代 SOTA 聊天模型；vince-pc 使用所选 AtlasInfer 制品/接入流程声明的默认模型。两端均以固定资产及摘要、实际 served name 与真实请求验收，不在未选型时写死仓库 fixture 的模型名。 |
| 本地管理 | 能力包接现有配置和唯一生命周期管理器，新增受管适配与既有进程、通用容器、NInfer、外部 upstream 和云端并存。 |
| 任务分类 | 首期交付 LLM／Embedding／Rerank 分类、兼容状态与路由防串。Embedding 和 Rerank 真实数据面 E01/E02 待单独裁决，届时确认对应 AF 数据面契约及任何新增管理 API 的事实源。 |
| 平台范围 | L1 只实现 Mac、Linux 两支。Windows 按项目架构暂列 Linux 分支的未来扩展。上层沿用统一的引擎、路由、服务与入口契约。 |

首期接入要求同时覆盖双端装机、实例归属、真实模型就绪和回退。只登记 AtlasInfer 为外部 upstream 是验证协议的备选，可先提供连接证据，受管生命周期和 RSI 仍需完成本方案的验收。

## 2. 六层源码对照

源码链接位于同一仓库。以上述 main SHA 锁定评审口径。

| 层 | 已具备 | 混合职责与首期补齐 |
| --- | --- | --- |
| **L0 宿主资源与资产** | [启动器](../../../packages/product/bin/lib.cjs) 选择运行时并解析根；[双根导入 A07](../../../packages/product/gateway/tests/test_a07_dual_root_drill.py) 验证旧源与新根隔离、模型文件保全。 | 资产散见于 argv、卷和包声明。统一登记来源、格式、版本/摘要及只读引用，缓存、日志和账本在实例可写根。两个活跃引擎的资源仲裁需另验。 |
| **L1 平台与隔离** | [device.py](../../../packages/product/gateway/atlasfabric_gateway/device.py) 提供 Mac 统一内存与 Linux NVIDIA 画像；[engines.py](../../../packages/product/gateway/atlasfabric_gateway/engines.py) 有进程、容器账本和实例内互斥。 | [部署向导](../../../packages/product/gateway/atlasfabric_gateway/deploy_wizard.py) 仍单独探测；通用容器按引擎名寻址并使用 `--gpus all`。将 L1 分为 Mac 进程/统一内存、Linux 进程或容器/GPU 两支，向上提供同形的能力、可核实身份和资源占用证据。 |
| **L2 引擎、上游与协议适配** | [安装处理](../../../packages/product/gateway/atlasfabric_gateway/engine_handlers.py) 把能力包装配进 `engines.json`；[目录](../../../packages/product/gateway/atlasfabric_gateway/packs_catalog.json) 有 NInfer override 和 Mac 合成占位；[proxy.py](../../../packages/product/gateway/atlasfabric_gateway/proxy.py) 有上游传输。 | 通用容器仅一组端口映射，健康检查见 HTTP 200 即通过。补 Mac 正式资产模板、AtlasInfer 双端口和目标模型证据。云端 provider、外部 profiles/bindings 及现有协议适配继续各按其域契约。 |
| **L3 模型与路由策略** | [pools.py](../../../packages/product/gateway/atlasfabric_gateway/pools.py) 管候选优先级、位置、健康、冷却和尝试预算；[直连解析](../../../packages/product/gateway/atlasfabric_gateway/cloud_handlers.py) 与[池 HTTP](../../../packages/product/gateway/atlasfabric_gateway/pools_http.py) 提供寻址、发现和预览。 | 旧本机按 `models` 字符串推断，云端/外部源有独立语义。为受管候选补任务、部署、运行代及目标模型身份。统一受管输入快照，覆盖裸名、显式本地、池预览及池实发。 |
| **L4 网关应用服务** | [server.py](../../../packages/product/gateway/atlasfabric_gateway/server.py) 组装 HTTP 与应用服务；[config.py](../../../packages/product/gateway/atlasfabric_gateway/config.py) 提供 CAS；[诊断契约](../../architecture/af-native-api-contract.md) 有既有只读诊断与升级读面。 | 新受管操作复用现有生命周期写者，补横跨安装、启停、旧管理入口、卸载和 reconcile 的归属验证。新增实例级只读 RSI 用例，诊断无运行变更权。 |
| **L5 接口与体验** | [本地工作台](../../../packages/console/src/workbenches/LocalWorkbench.tsx) 消费部署选项与 engines/packs；网关有 Chat、Messages、无状态 Responses。 | UI 当前还按平台字段筛目录。新增用例消费服务端兼容状态；Mac 浏览器访问 Linux 网关仍显示 Linux 宿主。AF 当前未注册 Embedding/Rerank 数据面，控制台按未开放展示。 |

**迁前审视记录**

| 原条目 | 处置及验收 |
| --- | --- |
| A01/A05/A06/A09 | 保留单 npm 产品、工作台和平台验收。K01 记录同原件，真实能力独立留证。 |
| A02/A03 | 保留各协议、池和配置写入语义。新增 AF 管理面登载原生契约并双向测试。K07–K09、K11–K12 为回归入口，E01/E02 启用前裁定契约归属。 |
| A07/A08 | 纳入两活跃根、资源争用、存量配置、只读资产及回退，验 K03–K06、K10、M03、L03。 |
| A12 | 延续能力包桥、存量 NInfer，并新增 Mac Metal 与 AtlasInfer 两个真实适配。MLX、vLLM、SGLang 新包作为后续候选。 |
| A04/A10/A11 | 保留壳生命周期和测试依赖版本，执行相关既有门禁。 |

继承 IF 的按任务选型、资源拒绝说明、外部实例保留、模型仓原地引用与失败恢复习惯。AF 沿用自己的生命周期、CAS 和发布链。[IF 资源账本](https://github.com/vincentlau2046/InferFabric/blob/v7.12.47/inferfabric/platform/resource.py) · [IF llama.cpp 适配](https://github.com/vincentlau2046/InferFabric/blob/v7.12.47/inferfabric/engine_adapter/llama_cpp.py)

## 3. 分段实施

所有实现归全局实现线，唯一主写。每段按 RED → GREEN 留证，分段送实现票，产品版本按合入序分配。

### P1 平台事实、身份和租约

汇聚 `device.py` 的宿主事实，部署建议、安装预检与工作台使用同一投影，保留旧 API 字段。新增部署持有可持久化的实例身份、配置指纹和运行代。Mac 核对 PID、系统进程启动时间和进程组；Linux 容器核对容器 ID、实例与运行代标签及端口绑定。旧 action 路径、adopt、开机 reconcile、卸载和孤儿收敛命中受管对象时也要走同一验证。旧 adopt 即使接收旧形配置也进入统一宿主锁，在同一锁段内查询预留/运行身份与端口、核验现场，最后写入账本或拒绝。遇到 A 根的预留或运行代，B 零写账、零信号。发现锁忙返回冲突，重试重新读取。仅有名称、PID 或监听端口时拒绝受管对象接管。旧 stop/卸载遇到未证实退出的受管实例，保留声明、运行账本及租约并回报待回收。现有外部引擎保持其原所有者。

**宿主资源事务。** `gateway.lock` 实际使用 `O_EXCL`，继续管理单根网关身份。宿主层复用 `upgrade_verify.py` 的持久锁文件与 `flock` 策略。同用户各根共用账户本机主目录下的 `.local/state/atlasfabric/resource-locks/ownership.lock`，目录 0700、文件 0600，启动时核对 owner 与真实路径，配置根无法改变锁域。共享锁负责串行化启动预留和旧 adopt 的归属决定，租约账本以资源键区分设备。锁文件保留稳定 inode，FD 不传给引擎。Mac 对统一内存重负载设单一资源域，预算账本登记峰值、系统保留和实际预算，首期同时至多一个重任务。Linux 按 GPU UUID 独占。锁顺序为根内生命周期互斥、宿主资源锁；管理配置写锁只用于读取快照/CAS，现场探测与等待在其外。跨用户、旧产品和外部运行时以现场占用证据判断，无法确认时拒绝分配。

启动在同一宿主锁内先记录预留的实例、端口和运行代，再发射。预拉取镜像与模型等待在锁外。发射后按预留身份重新取得锁，核对实际 PID/容器、启动时间和运行代，提交运行租约；之间预留持续有效。发射与记账之间中断时，现场身份不足的预留进入待核验。持锁进程被 SIGKILL 后内核释放 flock，另一根可进入核验阶段。持久租约继续阻止重用仍有活实例或未知占用的资源。查明旧代结束、资源可用后才可回收。验证 K02–K06、M02–M03、L03。

### P2 两端真实引擎与模型级就绪

**执行闸门（2026-12-29 用户裁决）**：先完成 0.1.70 的 P1 实现、整版验收和发布，随后 **暂停 0.1.71/P2 的实施**；预排版本及发布预授权不覆盖自动开始 P2。P2 新模型选型增量经双席复核、具体资产登记与后续开工确认后才可认领实现线。P2 中已完成或获准的外部证据登记不等同于受管引擎实现开工。

- **Mac**　正式目录条目拟用 `llm.llama-cpp-metal`，原合成占位继续用于测试。默认模型只选约 4B 参数的当代 SOTA 聊天模型，以 Metal 实测与内存效率选型，不与 Linux 共用大模型默认；具体 GGUF、量化、上下文及模板须在 P2 增量方案登记。控制台的本地推理安装向导登记操作者预置的二进制与 GGUF 资产。请求只引用本机已校验记录，服务端据模板组装 argv，配置装配复用能力包桥。P2 前须在 M01 记录二进制发布来源、提供方式、版本和 SHA256，及 GGUF 的来源、格式、版本/摘要。启动重新核验路径与摘要，缓存、日志落实例可写根。缺资产或摘要不符拒绝发射。Metal 未证实或实际仅 CPU 时该 Metal 部署不得标为已就绪。内存探测未知拒绝重负载启动。
- **Linux**　P2 前在 [Linux 环境台账](../../platform-requirements.md#atlasinfer-首期环境前置核对) 登记本机驱动、容器运行时、NVIDIA 工具版本，补上所选镜像所需的驱动/CUDA 条件及适配证据。使用所选 AtlasInfer 制品/接入流程的默认模型，不套用 Mac 的 4B 限制；在 L01 登记该默认模型、实际 served name 和资产摘要，固定其部署版本。AtlasInfer 采用固定 OCI digest、只读资产、独立可写缓存、指定一张 GPU 和固定参数模板，分别验证绑定回环的数据口和管理口。检查实际镜像的活性、ready 路径、数据面 served name 与管理端状态。管理口掉线只降低诊断可见性，数据面仍以自身证据判定。
- **共用证据**　分开进程存活、加载、目标模型就绪、未知/过期与归属冲突。证据含实例、运行代、任务、served name、观察时间、结果和原因。对所有声明模型的引擎，包括旧 Docker/NInfer，尽量采集有界的 served model 观测并区分匹配、不匹配、不可验证；首期将其作为新受管门禁。旧引擎保留现有路由判据，并单独显示模型证据状态。后续若把不匹配变成存量路由拒绝，先完成兼容签收。验证 M01–M03、L01–L03、K05–K08、K11。

### P3 三种入口同用受管资格

同一请求或预览以同一配置修订、统一候选视图及对应运行代计算。新受管别名登记时校验与现有池名、远程裸名及字面寻址的碰撞。运行快照出现后续冲突时返回可解释结果，禁止把冲突解析成另一来源。受管候选按任务、模型与运行证据过滤；旧 local 的双协议可服务规则独立标记，既有命名、Chat/Messages 桥和 Responses 协议行为各按现行契约。

| 入口 | 受管语义 |
| --- | --- |
| 受管裸名与 `local/<alias>` | 指向已绑定的部署。未就绪、证据过期、换代或任务不匹配时返回明确的本地错误，零上游发送。同名远程目标无法接替。 |
| 本地候选的池预览和实发 | 资格用相同选择规则。local-only 池未命中时零出站；单独允许远程位置且符合现有跨位策略的池可按尝试预算回退。预览零副作用，实发按现有流提交边界记账。 |
| 存量直连、云端与外部 upstream | 保留现有裸名、来源寻址、凭据、候选顺序与回退。已有兼容行为用回归测试固定。 |

控制台展示策略原因与实际落点，路由账本记录别名、模型、部署、运行代和配置修订。验证 K07–K09、K11。

### P4 RSI 读面与依赖守护

AtlasInfer 实例详情以登记实例 ID 和运行代查诊断。沿用管理读授权与 no-store 口径。适配器只访问该登记实例固定回环管理端口的状态读接口，限定只读方法、响应体积和时长，拒绝重定向。首期 AF 输出白名单为 `deployment_id`、`runtime_generation`、`observed_at`、`collection_state`、`reason_code`、`engine_version`、`runtime_state`、`served_model`、`queue_depth`。映射表须由实际镜像状态样本验证，未核实字段标未知，响应不透传原始配置、凭据、路径或调试内容。管理口超时、运行代过期和字段失配分别标记，诊断状态不写入路由健康账本。试跑、调优、外部裁判和应用操作另审。验证 L04、K12。

## 4. 持久边界、停止条件和同根回退

引擎声明、能力包、池继续各自走 CAS/事务，启动器保有产品根选择和版本。L4 管理服务是新受管启停事务的唯一写者，资产归用户库，状态由生命周期账本投影。新元数据使用扩展形状；在确定旧版读取方式、卸载依赖和回退迁移前不得冻结格式。占用未知、临时资源冲突、缺独占硬件窗口、无法核对制品和权重、镜像实际端点与声明不一致时停止对应受管切片。

1. 变更前保存并核验旧 AF 制品、配置代及能力包状态。现有受管备份涵盖配置和包状态，运行账本 `data/engines-state.json` 与宿主租约单独核对。记录旧运行对象归属及旧推理探针。
2. 撤受管部署的直连和池流量资格并按策略排空，核验新运行代退出、监听释放和设备回收。停止失败时保留归属证据、声明与租约，回退记为待回收。
3. 停候选网关后，在同一隔离根恢复已核验的旧配置代与能力包状态。回退固定使用这份旧快照，即使旧版能读取新字段。新运行账本与租约按现场证据归档或回收，禁止把新运行代当作旧资产接管。
4. 启动旧制品，核验已安装、运行及 runtime 版本戳，旧路由与真实请求通过，新增候选已撤出，模型资产前后摘要一致。恢复未完成时保留材料和阻塞原因。生产切换需另行安排。

## 5. 送复核事项

- **Mac**　确认预算账本、PID 与系统启动时间双核、正式包预置资产合同、固定端口夹具的隔离，以及同根旧制品回退。
- **Linux**　确认共享租约状态机与 OCI 真机兼容门、存量模型证据表达、三入口路由资格和 RSI 字段白名单。
- **共同**　核对验收 ID 和证据、关闭阻塞，确认唯一主写端与分段开工安排。v0.1 回执与 v0.2.1 变更映射见 [进度台账](progress.md)，正式回执字段见 [验收清单](acceptance.md#5-回执和证据)。

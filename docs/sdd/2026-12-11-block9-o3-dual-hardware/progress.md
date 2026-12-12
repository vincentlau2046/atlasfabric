# SDD ledger — plan: 块9 O3 双硬件工作台（0.1.20；接块8 O2 ledger R-O2-1..4）

设计状态：**v2（2026-12-11；Mac 方案评审「有保留通过」@评论 7602244800——S3-S6 明示可先行、S9 采 F-B 后随行；S7 待 F-A 机制说明定稿 ack）**｜
裁决依据：[gateway-pool-ux-optimization.md](../../architecture/gateway-pool-ux-optimization.md) **D7**（用户 2026-12-09 确认 D1–D7）+ 用户 2026-12-10「块5b Docker 发射可并入 O3」｜
范围：D7① 双硬件画像 + Mac engine_domain + 池 healthy 联动 + switch OSError 补漏 + 双平台 catalog 过滤 + idle_timeout_s；**块5b 全量收编**（T1–T5、Rulings B5-14..17、评审收编 F-1..F-7）｜
非目标：五区 UI 重塑与主题贯通（O5）、OAuth/配额三层（O4）、Mac 包实装与 Apple Silicon 真机（M1 窗口另约）、L1/L2 NVIDIA 真机签收（窗口另约，runbook 已备 docs/runbooks/l1-local-model-window.md，PR 在途）、自动重启已停引擎｜
回退动作：patch 位回退（docker 形态为引擎域增量校验与平行发射路径，进程发射路径行为零改动——B5-16 措辞按 R-O3-5 修正）；upgrade.py 整代回滚链不变。

## 一、迁前审视（[migration-review.md](../../architecture/migration-review.md) §1）

### 基线与范围

- **源/目标仓 SHA**：AF `origin/main` `af6a495`（0.1.19 已发布；O1 httpx+池加固、O2 协议全桥已合）；IF 冻结基线 `8c9f490`——本轮**零触达**（无 cat-file 需求，5b 评审已提供全部 IF 侧事实）。
- **生产/已合/分支/提案**：生产 = vince-pc 现网 NInfer Docker :8007 走 IF 框架路径（**本轮不触碰**；O3 完成后该能力在 AF 有等价交付路径，切换归生产切换裁决）；已合 = O1/O2；本 ledger = 提案（草案 v1）。
- **边界一句话**：用户在 AF 网关上以进程或 Docker 容器形态声明本地引擎，网关按宿主硬件画像呈现引擎域与部署目录、按健康状态把本地就绪引擎吸入模型池（未就绪自动走云备用）、空闲到期自动归还资源。
- **输入**：engines.json spec（进程形态 `launch.argv` / 新容器形态 `type:"docker"`）、packs_catalog.json、宿主采集面（`nvidia-smi` / `sysctl`+`vm_stat` / `docker` CLI）、`spec.health_url` 探活端点。
- **输出**：`/api/gpu` 双硬件画像、`capabilities.engine_domain` 平台化、容器生命周期（run/classify/stop/rm）、`/admin/packs/catalog` 平台过滤视图、池 `build_runtime_view` healthy 联动。
- **状态写入者**：engines.py（生命周期与账本唯一写者，含 container_id）、server.py 安装域（catalog→spec 桥）、device.py **只读采集零写状态**。
- **外部依赖**：docker CLI（Linux，可缺 → fail-visible B5-15）、nvidia-smi（可缺 → 画像降级 unknown 不抛）、sysctl/vm_stat（darwin，同降级）。
- **必须保留的失败行为**：5a classify 三态/秒退快失败/并发单启动/switch 转移表/A-ENG5 health_url 覆盖探活（engines.py:304-322 已在案）；B5-16 进程发射路径行为零改动；B5-15 docker 不可用 fail-visible（不重试不拖垮网关）；O1 池冷却双指纹/阶梯熔断/两段 read 语义不变。

### 逐项过清单（[migration-baseline.md](../../architecture/migration-baseline.md) @af6a495）

| 清单 ID | af6a495 现状证据 | 本次处置 | 影响与验收口径 |
|---|---|---|---|
| A01 产品发布（baseline:21） | 构建审计含 gateway 树原生扩展禁令（0.1.18 落） | **保留守住** | docker 形态纯 Python 校验 + CLI 子进程调用，零新增 wheel/原生扩展；新增 catalog 条目一律合成占位（真名走 R-O3-2 override，不触公开仓脱敏红线）。验收：双端构建全件同 sha + 占位条目无私名 |
| A06 运行时分发（baseline:26） | `engines.py` 仅 `subprocess.Popen(argv)`（engines.py:238-245），无 Docker 发射；`_RUNTIME_ALLOWED` 无 docker 字段（packs.py:55） | **纳入**（5b T1/T2 收编） | Docker 发射/归属/停止/清理 + 平台依赖分层（catalog platforms 门禁）。验收：mock docker 单测全链 + 隔离 docker e2e + docker 缺失 SKIP 如实标注 |
| A07 存量数据（baseline:27） | engines.json CAS+完整性侧车+upgrade.py 整代回滚（0.1.8–0.1.12 链） | **纳入（增量）** | 新增 `type:"docker"` spec 形态、账本 `container_id`（engines.py store 唯一写者）、`idle_timeout_s` 可选字段；旧进程 spec 校验与发射零改动；无 schema version bump（向后兼容增量）。验收：旧 spec 全量回归 + 新字段 CAS 冲突用例 + upgrade.py 回滚链不改动 |
| A08 网关接管（baseline:28） | `switch()` 回滚仅捕 `EngineOpError`（engines.py:588）——裸 `OSError`（可执行文件缺失等）逃逸：已停自有引擎不回滚；`build_runtime_view` 就绪=owned∧非过渡态（pools.py:272-296），无健康条件 | **纳入（补漏+联动）** | switch OSError 回滚（S8）；healthy 联动仅池域（S7，R-O3-3）。互斥/转移表/设备锁语义原样。验收：RED 三件（OSError 回滚重启旧引擎 / starting 不吸池流量 / idle 到期归还） |
| A09 各槽验收（baseline:29） | e2e 有 docker 缺失 SKIP 先例（#65 配方） | **纳入** | 无 GPU/docker 冒烟（stub-docker/SKIP）与真机签收（L1 NInfer、M1 Mac 实装）分开记录；真机按 runbook 预约当次授权，本块不含 |
| A12 能力包断层（baseline:32） | 关闭条件=两端现网能力在 AF 等价交付且证据齐备；Mac 现网包形态未表达、vince-pc NInfer 走 IF | **纳入**（关闭条件 Linux 半边） | NInfer Docker 交付路径（5b 收编 S4/S6）+ Mac 包形态结构表达（S5 平台条目，实装归 M1）。重审窗口=O3 验收+0.1.23 收官审计 |
| A02/A03/A05/A04/A10/A11 | O1 已收池契约与双入口；UI 重塑归 O5；A04/A10/A11 宿主订阅与测试基建域 | **不适用** | 与本块无交集；A10/A11 既有专项挂账不变 |

### A07 持久配置 PR 检查（slot-12 契约）

- 唯一读写者：engines.json spec = 用户经 `PUT /admin/engines` 写、server 校验、engines.py 读执行；`container_id` = engines.py store 运行时账本唯一写者（不入用户 spec）；`idle_timeout_s` = 用户 spec 字段、reaper 读。
- 版本与旧格式：无 schema version bump；旧进程 spec 逐字节兼容（校验分派按类型，进程分支行为不变——R-O3-5 口径）。
- 预设与覆盖：无新预设面；override（R-O3-2）仅安装请求参数，不落 catalog。
- 失败/回滚用例：docker spec 校验失败不落半态（CAS 既有）；S3 RED 含「docker spec 无 launch 可写入、进程 spec 无 launch 仍 400」；upgrade.py 整代回滚链不改动。

### 新发现问题（评审收编入设计，实锚状态注明）

- **N-O3-1（F-3 裁决输入）**：`--gpus` 映射缺裁决 → R-O3-1。
- **N-O3-2（F-4 实锚更新）**：manifest 层 `platforms` 校验**已在**（packs.py:51,80-87，#65 时代落地）；F-4 指认的缺口（admit 未传宿主平台 + 条目层过滤）在 af6a495 的等价点**待 S5 首步重锚**后再写 RED。
- **N-O3-3（A-2 前置已满足）**：`probe_health` 支持 `spec.health_url` 覆盖探活（engines.py:304-322，0.1.17 A-ENG5）——S7 联动前置「非默认健康端点可达 healthy」只需补用例钉死，无机制缺口。
- **N-O3-4（F-2 重锚）**：5b 评审锚 server.py:3303@5b133ae 已漂移；af6a495 实锚 = **server.py:5096-5098**（`launch.argv` 无条件必填）+ engines.py:238-245（Popen 消费）。

### 停止条件核查

不触冻结 IF 仓（零 cat-file 需求）；不越权处置非 AF 自有进程/容器（classify foreign 红线 + docker 仅处置 `af-<engine_id>` 名容器）；不修改 `~/.atlasfabric` 之外宿主文件；不破坏 0.1.19 配置域与 upgrade.py 回滚链；真机 L1/M1 另约当次授权。**无阻塞。**

## 二、方案（migration-review.md §2）

**推荐做法（S1–S10）**——单轨桥统一入口不变；**备选** = 独立 container-runtime 适配包，**拒**：拆分即第二个安装物，违背单 tarball 交付边界，且块5 已裁 manifest→engines.json 单轨桥为唯一入口。

- **S1 device.py 双硬件画像**：`NvidiaCudaAdapter`（linux-x64，`nvidia-smi --query-gpu=...` 解析型号/VRAM 已用总量/利用率/external_hint）+ `AppleSiliconAdapter`（darwin-arm64，sysctl 芯片型号 + vm_stat 统一内存压力，扣除预留后推理可用预算）；工具缺失/解析失败降级 `unknown` 不抛；接入 `/api/gpu`（既有 `_gpu_capability` TTL 缓存面复用，server.py:970-973 观测面「不得逐请求同步支付」约束沿用）。RED：解析 fixture + 缺失降级。
- **S2 engine_domain 平台化**：server.py:1131 `bool(engines) or sys.platform.startswith("linux")` → `bool(engines) or _engine_host_capable()`（linux 或 darwin-arm64）。RED：darwin-arm64 零实例 → true（修复 D7 指认的全新 Mac 误折叠）。
- **S3 容器 spec 校验（5b T1 + F-1/F-2）**：`_RUNTIME_ALLOWED`（packs.py:55）放行 docker 字段；spec 校验（server.py:5096 处）**按类型条件必填**：`type:"docker"` 必填 image/port/models、volumes 条目 host 绝对路径、`launch` 与 docker 互斥（同现 400）；进程形态校验行为零改动。RED：docker spec 无 launch 可写入 / 进程 spec 无 launch 仍 400 / 互斥 400 / volumes host 相对路径 400。
- **S4 Docker 发射器（5b T2 + F-3 + B5-15/16）**：发射 `docker run -d --name af-<engine_id> -p <port>:<port> [-v host:container[:ro]] [-e K=V] [--gpus all]`（--gpus 按 R-O3-1）；classify 扩展：docker 形态走 `docker inspect` 按容器名三态（running→owned / 名存非 running→stopped / 端口被非 AF 持→foreign）；stop=`docker stop`→`docker rm`；docker CLI 不可用 fail-visible `docker_unavailable`（不重试、管理面 502 同族）；reconcile 识别孤儿容器收敛；账本记 container_id；**只处置 AF 自有容器**。
- **S5 catalog 平台门禁 + override（5b T3 + F-4/F-5/F-6）**：catalog 条目层 `platforms` 字段 + install 门禁传宿主平台（不符拒装 fail-visible）；新条目 `llm.ninfer`（platforms:["linux"]，docker 形态占位镜像）+ `llm.stub-docker`（合成镜像，隔离 e2e 用）+ Mac 结构表达条目（platforms:["darwin"]，不实施发射）；override 通道与 `synthetic_placeholder` 按 R-O3-2；deploy_wizard ENGINE_IDS（deploy_wizard.py:19）增容器形态条目（R-O3-6）。
- **S6 原地模型引用（5b T4 + B5-17）**：manifest models → volumes host 只读挂载，不复制权重；安装校验路径在场（缺失 fail-closed 带 cause）；卸载不动模型引用。
- **S7 池 healthy 联动（D7① + N-O3-3）**：`build_runtime_view`（pools.py:272）engine_states 增 `health` 字段（mgr 快照同代事务带出，S5b #2 语义保持）；local 就绪 = owned ∧ 非过渡态 ∧ `health=="healthy"`——starting/unhealthy 不吸池流量，池自动落云备用；前置用例：非默认 health_url 引擎探活 healthy → 吸流（A-ENG5 机制已在案）。直连路径语义不变（R-O3-3）。
- **S8 switch OSError 回滚（D7②）**：engines.py:588 `except EngineOpError` → `except (EngineOpError, OSError)`，回滚已停引擎（rolled 重启语义与既有回滚同路径）。RED：start 抛 OSError → rolled 引擎重启 + StartFailed。
- **S9 idle_timeout_s（D7②）**：spec 可选字段（int 秒，缺省无）；到期条件 = owned ∧ 无在途请求 ∧ 距上次请求超时 → 走既有 stop 全归还（R-O3-4）；reaper 为轻量定时线程（随 GatewayServer 生命周期启停，间隔常量；不假设既有周期循环）；在途判定与 last_activity 由数据面记账钩子喂给 mgr（内存计数，重启归零=重新计时）；到期 stop 与手动 stop 同锁同路径，失败记账下轮重试幂等。
- **S10 验收+版本**：隔离 docker e2e 步（docker 缺失 SKIP）；双端构建同 sha（审计零新增原生扩展）；0.1.20 三镜像 + 双 CHANGELOG。

**失败语义**：docker 不可用 fail-visible（B5-15）；占位镜像无 override 拒装（R-O3-2）；volumes host 缺失 fail-closed；idle 到期 stop 失败记账重试；OSError 回滚后 StartFailed 带回滚明细（既有形态）。

**复用面**：5a classify/probe_health/stop/reconcile/账本、#65 installer+manifest 校验（platforms 已在）、O1 冷却/熔断语义（S7 只改吸入条件）、A-ENG5 health_url、`_gpu_capability` TTL 面。

## 三、Rulings（草案期）

- **R-O3-1（F-3 裁决）**：`gpu_role ∈ {exclusive, shared}` → 发射带 `--gpus all`；`none` → 不带。理由：单 GPU 宿主（vince-pc 与 L1 现场）下 all 与 device=N 等价，spec 无 device 索引字段，多卡 pinning 无当期需求（防 Speculative Generality）。代价：多卡宿主容器可见全部卡——当期 e2e/真机均单卡受控，不构成风险；重审窗口 = L2 多卡真机需求落地时。
- **R-O3-2（F-5 通道）**：安装请求体增可选 `image_override`（非空字符串）；install worker build_engine_spec 时优先取用；catalog 条目可标 `synthetic_placeholder: true`——有标记且无 override → 拒装 fail-visible（`catalog_placeholder_requires_override`）。catalog 公开文件永不写真名（脱敏红线）。
- **R-O3-3（联动范围）**：healthy 联动仅池域 `build_runtime_view`；直连路径既有 local_not_ready 语义不变；联动开启前置 = 非默认 health_url→healthy 用例落绿（N-O3-3）。
- **R-O3-4（idle 语义）**：到期走既有 stop（显存/内存全归还）；不做 sleep 半占位、不做自动重启（已停引擎由用户手动或池路由恢复——池域走云备用、直连 503 既有语义）；sleeping 单槽位手动语义不变。
- **R-O3-5（F-7 措辞）**：B5-16 修正为「**进程发射路径行为零改动**」——S3 校验层按类型分派属解析面改动，不属发射行为。
- **R-O3-6（F-6）**：deploy_wizard ENGINE_IDS 增容器形态（随 S5 落）。
- **R-O3-7（bind-mount v1 口径）**：docker volumes 安全面 = 写路径校验 + 发射重检共用 denylist（root/socket/运行时 socket/系统目录，realpath 归一，宁可误拒）+ manifest 派生卷强制 ro；口径与延窗项（operator-owned allowlist、TOCTOU 真钉、目录型 socket 暴露、大小写绕过）详见「评审收编 v3」——重审窗口 = 收官审计。

## 评审收编（块5b F-1..F-7 @PR#90 评审帖 → 本次落点）

| 5b 评审项 | af6a495 实锚 | 落点 |
|---|---|---|
| F-1 桥写死进程形态 | packs.py:55 `_RUNTIME_ALLOWED={"engine","launch_argv"}` | S3（白名单放行+按类型分派） |
| F-2 launch 无条件必填 | server.py:5096-5098（5b133ae:3303 已漂移） | S3（条件必填+双 RED） |
| F-3 --gpus 缺映射 | 无（新增发射面） | S4 + R-O3-1 |
| F-4 平台门禁落点 | manifest platforms 已在 packs.py:51,80-87；admit 缺口待 S5 重锚 | S5（条目层+门禁传参） |
| F-5 真名注入无通道 | 无 | S5 + R-O3-2 |
| F-6 wizard 无 docker | deploy_wizard.py:19 | S5 + R-O3-6 |
| F-7 B5-16 措辞 | — | R-O3-5 |

## 评审收编 v2（Mac fabric-reviewer @c39eef4，2026-12-11；PR#99 评论 7602244800）

结论：**有保留通过**——实锚十处逐一开文件核验通过；S1/S2/S8 diff 级轻确认（RED 用例旧码必挂）；红线面全守住；R-O3-1..6 全部同意；单线门禁与认领块合规。S1/S2/S8 已落地（c39eef4/feda54d/6e68105）。

- **F-A（定稿前置，仅 S7）——healthy 采集机制（采 Mac 建议三条入方案）**：① 健康采集走**独立节拍**——复用 health_mon 的 interval 模式或 mgr 内 TTL 缓存（probe 复用既有 budget 语义），**禁在 `build_runtime_view` 5 个调用点（2498/2572/2648/2661/数据面逐请求路由 server.py:3035）现做探活**（防复刻 I13 反模式，热路径不得逐请求同步支付）；② engine_states.health 为**快照读**；探活不可达/超时 → unhealthy → 不吸流落云；③ 时滞容忍口径：health 本质是另一时刻的观测，与 S5b #2 同代事务的候选/凭据不要求同时刻——路由决策容忍一个采集节拍的时滞（S7 用例注释写明）。**S7 待 Mac 对本节 ack 后开工。**
- **F-B（建议，S9，采入）**：① reaper 在 stop 路径锁内**复查在途计数**，有增量即本轮放弃（best-effort；余量口径=与手动 stop 同族的竞态窗口）；② 零流量起点写死：**无 last_activity 时自 started_at 起算**（引擎启动后从未服务也会到期归还，与 idle_timeout 语义一致），进 RED。
- **F-C（建议，S4，采入 RED）**：`docker run` 中途失败（镜像拉取失败/端口竞态/daemon 中途掉线）→ StartFailed 族收场 + docker stderr 摘要 + **账本不落 container_id**（不落半态）。
- **F-D（记账）**：0.1.20 版本位三镜像 + 双 CHANGELOG 随 S10 落齐，合入前自查。
- **F-A 勘误（S7b 记账顺手更正）**：F-A① 的 build_runtime_view 五调用点行号更正为 server.py **2517/2591/2667/2680/3054**（原 2498/2572/2648/2661/3035 系承 Mac 评审原文偏移，非代码漂移）。

## 评审收编 v3（commit 安全评审处置，vince-pc 实施 session @块9 O3；2026-12-11）

实施期间 commit 安全评审共八批（第二至九批编号承评审帖），全部折入块9 O3 分支；各批 SHA 与 RED 记录见对应 commit。账目：

- **第二批（S3b，commit 6df6872，fix(server)）**：bind-mount v1 denylist（root/socket 文件/运行时 socket 名，realpath 归一）＋ env 保护键对齐（A-ENG3 同边界，桥通道经 worker 同一 _validate_engines 收口）＋ 合成镜像供应链面（占位条目全集 synthetic_placeholder + 发射 --pull=never）＋ 随片修 switch 容器目标返回字段。
- **第三批（S3c，commit ea82999，fix(server,engines)）**：--mount 结构化语法（位置参数切分歧义消除）＋ 发射时重检（TOCTOU v1：缺省/不可解析即拒）＋ 系统目录 denylist ＋ env 键文法 ＋ --pull=never 命名空间派生。
- **第四批（S3d，commit 5cb9a45，fix(engines,packs)）**：发射前两字段全量校验（旧 spec 也在发射面拒）＋ source 传 realpath（校验对象=挂载对象）＋ denylist 条目归一 ＋ 镜像引用归一（docker.io 系前缀+小写）＋ env 错误脱敏（不回显键串）。
- **第五批（S9b，commits a985390 + 4cf5395，fix(engines,server)）**：直路在途释放 try/finally 兜底＋池路径先校验后占额＋draining 协议＋代际绑定计数＋reaper 协作式取消。第八批通知先于首 commit 到达但未及折入（实施时序偏差，如实记账）——第八批 4 项随后以 4cf5395 落盘，两 commit 均在本分支、终态树全套绿；未做历史改写。
- **第六批（S7b，commit bd97786，fix(pools)）**：健康门 fail-open 闭合（须新鲜 healthy 观测——F-A 口径违背修复）＋ 观测代际/身份绑定 ＋ docker 探活目的地核验 ＋ 探活截止线纪律；配套 monitor 启动首轮扫描＋游标轮转。
- **第七批（S3e，commit 见 git log，fix(engines)）**：mount 字段文法检查覆盖最终序列化值（realpath source/target）＋ no-pull 政策持久化（pull_policy 字段三重判据）＋ 引用归一补 registry-1.docker.io 与 @digest。
- **第八批（折入 S9b 同 commit）**：reaper 原子转移（_inflight_lock 单临界区）＋ 准入代际匹配 ＋ 池面响应泄漏关闭 ＋ draining 拒绝 admitted=False 语义。
- **R-O3-7（bind-mount v1 口径，新增 Ruling）**：spec 写入者本就持有 launch.argv=宿主任意执行（可写挂载对其不构成提权）；本门封「容器内工作负载（外部镜像，信任面不同）触达宿主密钥/运行时」——root/socket/运行时 socket/系统目录 denylist + manifest 派生卷强制 ro 覆盖 v1；完整 operator-owned 目录树 allowlist、TOCTOU 真钉（daemon 侧解析/O_PATH pin）、目录型 socket 暴露、大小写不敏感卷挂 denylist 绕过（Linux-only docker 形态无实际暴露面）= 同窗口重审（收官审计）。
- **波次终态**：第九批起，安全评审新波若仅含延窗家族/纯硬化变体，不再派修——ledger 本节记「N 波终态 + 余项归并 R-O3-7」即收口（第八批通知已立此约）。

## 任务分解（TDD）

- [x] S1 device.py 双硬件画像（RED：nvidia-smi/vm_stat 解析 + 缺失降级 unknown）——c39eef4
- [x] S2 engine_domain 平台化（RED：darwin-arm64 零实例 true）——feda54d
- [x] S3 容器 spec 校验（RED：条件必填/互斥/volumes 约束四件）——4f7f2cb
- [x] S4 Docker 发射器（RED：--gpus 按角色/fail-visible/自有容器红线/classify 三态/run 中途失败收场不落半态 F-C）——6797a33
- [x] S5 catalog 平台门禁+override+wizard（RED：平台不符拒装/占位无 override 拒装/override 不落 catalog）——3990256（F-4 重锚结论：admit 宿主平台传参已在 af6a495 实锚 = server.py install handler `platform=packs_mod.detect_platform()`，缺口仅条目层——本轮补条目层白名单/门禁/占位通道）
- [x] S6 原地模型引用（RED：路径缺失拒装/卸载不动模型）——e9e7552
- [x] S7 池 healthy 联动（F-A 机制三条已入 ledger；Mac 定稿 ack 后开工）（RED：starting 不吸流/unhealthy 落云/health_url healthy 吸流）——4656b24（S7b fail-open 闭合随第六批安全评审 bd97786）
- [x] S8 switch OSError 回滚（RED：OSError → rolled 重启+StartFailed）——6e68105（含回滚重启同面放宽，评审轻确认）
- [x] S9 idle_timeout_s（F-B 采入：锁内复查在途计数 best-effort + 零流量自 started_at 起算）（RED：到期 stop 归还/在途不触发/失败幂等/零流量起点）——452bfba（S9b 记账语义五批收口随第五+八批 4cf5395）
- [x] S10 验收+版本 0.1.20（隔离 docker e2e + 双端同 sha + 双 CHANGELOG）——见「S10 收口记账」节（vince-pc 端；双端同 sha 对账归发布链）

## S10 收口记账（2026-12-11，vince-pc 端）

- **版本位 0.1.20 三镜像**：`packages/product/package.json` + `gateway/pyproject.toml` + `gateway/atlasfabric_gateway/__init__.py` → 0.1.20（`test_version_mirror` 绿；@atlaswork/* 0.1.x patch 位纪律；全树无其他版本承载文件——余下 0.1.19 字样均为块注释历史标注）。
- **双 CHANGELOG**：根 `[0.1.28]` + 产品 `[0.1.20]`（块9 O3 全范围、脱敏、面向用户）。顺带处置：产品 CHANGELOG 缺失 `[0.1.19]` 条目（5323f88「双 CHANGELOG」实际只落根侧）——按根 `[0.1.27]` 摘要回填、标（正式发布），留 Mac 终审复核。
- **e2e**：候选制品 `atlaswork-atlasfabric-0.1.20.tgz`（vince-pc 构建，sha256 `a6bf75ee1884efd72bb0be09dcdc2ac145db35da1863f17b226d36f435f0158c`，含本节两处真机缺陷修复）；**步 34 隔离 docker 全链 PASS**（`PASS: 34 docker 容器引擎全链（安装 override→桥写 spec→start→数据面→stop→卸载；镜像本地合成不外拉，BASE=python:3.13-slim）`，本机 docker 29.1.3 实跑）；SKIP 四类如实标注（docker 不在场 / daemon 不可达 / 非 linux 宿主 / 本地无 python 基础镜像——离线约束不外拉；CI runner 无本地 python 基础镜像即干净跳过）；步 22 期望对齐 S5 目录语义 + 步 23 对齐 R-O3-6（见下）；全量 `PRODUCT-E2E PASS`（步 1–34，52 PASS 行）。
- **e2e 步 22 期望对齐 S5 目录语义**：CI 首跑 `目录缺项（期望 [1 llm.stub-echo stub-pack-model] 实得 [4 llm.stub-echo stub-pack-model]）`定性 = 期望过时、**实现无过失**——S5 钉死的语义是列表面全集可见（`load_catalog` 无平台过滤，darwin 条目按 platforms 标注呈现）+ 门禁在安装面（409 platform_unsupported，`test_block9_s5_catalog` 已锚）。期望改按 pack_id 集合断言（宿主无关四条目）+ 首条 stub-echo。
- **e2e 实证两处 docker 真机缺陷（S4 遗留，本轮修复 + 单测钉住）**：
  1. `_docker_inspect_running` 「对象不存在」判据按旧版 stderr 大写 `No such object` 匹配——docker 29.x 起为小写 `error: no such object`，classify 误抛 docker_unavailable，全新容器引擎启动恒 502（单测 mock 复刻了旧大小写故未捕获）。修：小写归一匹配（`test_missing_container_docker29_stderr_form`，RED 取证）。
  2. `docker stop -t 10` 与 `_docker()` CLI 子进程预算同值 10s——PID 1 未装 SIGTERM 处理的容器（python http.server 等一大类镜像）SIGTERM 被内核对 PID 1 的忽略语义吞掉，grace 恒吃满（实测 10.17s）→ 停止恒超时误报 docker_stop_failed 502（容器实际终被 SIGKILL，网关却报失败）。修：`_DOCKER_STOP_TIMEOUT_S=30` 专属预算（`test_stop_cli_timeout_exceeds_stop_grace`，RED 取证；FakeRunner 增 kwargs 记录）。
- **测试基建硬化（pkill 同族）**：gateway `test_engine_manager.setUpModule` 孤儿清理补 `-m atlasfabric_gateway._stub_engine` 形态（包桥 launch_argv 形态漏杀曾致一次全套 4 个假失败；`StubOrphanCleanupTest` RED 取证）；e2e trap 同步补包引擎形态清理（按本次临时 home 作用域，不误伤宿主其他实例）并替换失配的死模式 `stub-engine.py`；console `test-isolation.probe.test.ts` 计时探针 `>=5` → `>0`（A10 探针毫秒粒度竞态，意图=「真实计时器未被伪造」证明不变，文件头注明勿回改）。
- **全套回归（终态树）**：gateway pytest **1232 passed + 1 skipped + 19 subtests**（451.70s；较首轮 +2 = 本节两处真机缺陷的 RED 钉；首轮 1230+1+19@452.53s 为缺陷修复前基线）；console vitest 612 passed（68 文件）；候选制品 e2e 全量 PASS（步 1–34）。
- **双端同 sha**：Mac 端对同 base 的构建同 sha 对账归发布链（本块未 tag/发布）。

### 顺带观察

- a) 池路径畸形 `/v1/messages` 以连接闭合代 400 信封——S9b 前后同面、既有行为，留 Mac 终审复核。
- b) pkill 硬化已修（见上：setUpModule `-m` 形态补齐 + e2e trap 作用域化）。
- c) docker 镜像端口契约：发射命令 `-p <spec.port>:<spec.port>` 且无 CMD 传参/动态端口 env 通道——容器内服务须自听 spec 指派端口；步 34 以「安装后、发射前按 spec 端口本地构建镜像」桥接。真镜像（固定内部端口，如 NInfer）接入需 env/配置通道或 spec 侧 container_port 表达——留终审 / R-O3-7 同窗重审。

## 进入实现的最小记录（migration-review.md §2）

`设计状态：草案 v1（待 Mac 评审定稿）｜裁决日期与范围：D7@2026-12-09 + 5b 并入@2026-12-10；本块=O3 全量+5b 收编｜保留项：进程发射行为零改动、池冷却语义、classify 红线、upgrade.py 链、单 tarball 禁原生扩展｜必验平台与隔离方式：双端单测（darwin 画像降级 mock）+ Linux 隔离 docker e2e + 真机 L1/M1 另约 runbook 授权｜回退动作：patch 位回退 + upgrade.py 整代｜负责端：vince-pc 实施；Mac fabric-reviewer 评审 + darwin 侧验收`

## 发版收口（2026-12-11，vince-pc 发版主责端）

- **合入**：PR #99 merge → main `f5d9a8d`（CI 四检查全绿 @394c1ac：af-mainline / impl-line-gate / product-e2e 1m33s / test-build 9m16s；产品 CHANGELOG [0.1.19] 回填条目经 Mac 终审核实在案）。
- **tag/Release**：`v0.1.20`（annotated）落在已验收构建提交 `394c1ac`（v0.1.19 同款先例）；Release 资产 = 验收原件 tgz + sidecar .sha256（a6bf75ee…f0158c）。
- **publish**：run 48716863472（workflow_dispatch tag+expected_sha256）——SHA256 门禁过；`npm publish --provenance` 步**成功确凿**（`+ @atlaswork/atlasfabric@0.1.20`、provenance sigstore logIndex=4341491478、tarball shasum=67e866ba…）；其后 registry 复核步 8 轮 585s 全 404 判红——0.1.19 同族传播延迟，按工作流自带指引「勿直接重发（409 碰撞）」执行。
- **传播窗实测**：发布受理 ~04:56Z → registry 可见 ~05:26Z（约 30 分钟；0.1.19 约 8 分钟）——同族第二例窗漂移；publish.yml 复核步窗（585s）不足，建议加长复核窗或复核失败退出码专门化，归门禁基建专项（不阻塞本版、不改已发布事实）。
- **三验（发版端 vince-pc 独自完成——release-verification-split 纪律）**：①registry `dist.integrity`=`sha512-Q5jof7pIgJdka…` 与验收原件 sha512 逐字符 MATCH；②attestations SLSA v1（predicateType slsa.dev/provenance/v1）在案；③`dist-tags.latest=0.1.20`；④registry tarball 下载对账 = 验收原件**逐字节同**（a6bf75ee…f0158c）。四项全过，0.1.20 发布完整闭环。
- **Mac 侧记录**：终审通过（评论 7608949282，四项点名重点全核）+ artifact-accept 逐字节同；独立 integrity 复核邀请已发（registry 稳定后）。

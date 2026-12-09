# 原排除项全量盘点——冻结基线对标审计（0.1.17 T1 · 原排除项分册）

- 日期：2026-12-09｜基线：IF 冻结 main `8c9f490`（对象级只读：`git -C /home/vince/inferfabric show/ls-tree 8c9f490:<path>`）｜AF 侧：worktree `/tmp/af-b5b`（= origin/main，0.1.16 收口后）
- 范围：B6-5（2026-12-09 用户裁决）回收的原排除项——框架引擎适配器（9 文件）、vllm/sglang/comfyui 包化发射、及 AF 尚未吸收的其余能力面；另含 AF 已实现面与 IF process_manager 公共语义的交叉核对。
- 红线合规：IF 仓仅 `git show`/`ls-tree` 只读，未 checkout/未建 worktree/未运行其代码/未触端口。
- 判定口径（对齐 T1 三态）：**等价**｜**有意差异**（AF 红线或已裁决语义，不动）｜**缺口**（基线有 AF 无 → B 类，0.1.18+ 队列）｜**A 类候选**（已实现但与基线语义不一致 → 0.1.17 闭合候选，见 §8）。
- 脱敏：本文不含真实模型名/价格/provider 组合/密钥；模型以「示例模型」表述，镜像以「框架官方镜像（钉版）」表述。

## 1. 框架引擎适配器域（IF `engine_adapter/` 9 文件）

IF 形态：每引擎一个 Adapter 类（注册表分发），统一 ABC 钩子面 + ProcessManager 委托。AF 形态：声明式 engine spec（launch.argv 自由声明）+ 通用发射器 + 三态探针，无 per-engine 适配器——**架构上位等价**，钩子面承接见各行。

| 适配器 | 能力面（≤8 行） | AF 现状 | 判定 |
|---|---|---|---|
| base.py | ABC：check_health/get_context_window/validate_config/start/stop/is_alive + 可选钩子：fetch_engine_metrics、sleep/wake、场景调优四钩子（scenario_fields/engine_caps/validate_scenario/restart）、get_pid、_stop_docker_container 助手 | 无等价抽象；通用 spec+发射器覆盖 start/stop/health/is_alive；指标/调优/容器 stop 钩子无承接 | 缺口（随 Q6/Q8；架构替代=有意差异） |
| vllm.py | 健康 `/health`；窗口=max_model_len；typed 校验（model_dir/served_name/gpu_mem_util∈(0,1]/conda_env/docker_image）；start 按 resolved_deployment 分发 conda killpg 或 docker；指标 `/metrics`（框架前缀解析）；sleep=POST `/sleep?level=2`，wake=杀进程冷重启 | 无 vllm 条目；sleep 端点语义已收（engines.py 同款 + sleep.enabled 声明）；包化/typed 校验/指标缺 | 缺口（Q3）；sleep=等价 |
| sglang.py | 健康 `/health`；docker-only（无 conda 形态）；`--enable-metrics` 旗标；stop=优雅 docker stop（kill→stop 修正在案）+ wait_gpu_free fail-closed；指标前缀 vllm:→sglang: 回退 | 无；同 vllm 行 | 缺口（Q3） |
| comfyui.py | 健康 `/system_stats`（health_url 可覆盖）；conda python main.py 直启（--listen/--port/extra_flags）；无指标、无窗口概念 | 无；AF probe_health 硬编码端点集覆盖不了 /system_stats（A-2） | 缺口（Q4） |
| llama_cpp.py | 健康 `/health`；model_path 校验；CPU 形态；managed=受管运行时试点（embedding/rerank 端点旗标选择）；无指标 | deploy_wizard 引擎枚举含 llama_cpp（仅标签面）；发射/包化缺 | 缺口（Q5） |
| ollama.py（双适配器） | 外部共享 daemon（固定端口）注册式模型：无进程管理，`/api/tags` 健康；ollama_daemon=外部基础设施声明，start/stop 全外部 | 无 external-daemon 形态；AF 对外部端点=拒管（foreign）+ cloud profile 转发近似 | 有意差异为主（所有权红线延伸）；注册式模型面低优先归 Q7 |
| ninfer.py | 健康 `/v1/models`；weight_path 存在性校验；容器参数面（并发/上下文/KV 池与精度/prefill chunk/MTP/media 缓存 MiB）；场景调优钩子（引擎硬限钳制 + 超卖/满载余量公式）；restart 走 GPU 状态机编排（在途 503+Retry-After）；指标双源=引擎 `/metrics` Prometheus + `docker logs` 正则兜底 | 5b 已排 NInfer 包化条目（manifest 桥）；参数面/调优钩子/日志兜底指标未收 | 缺口（参数面归 Q2、指标归 Q6、调优归 Q8） |
| asr.py | 健康 `/health`（health_url 可覆盖）；conda env + start_cmd 自由命令形态；预热慢→健康超时可配（默认 180s）；无指标 | CAPABILITIES 枚举含 asr，无包化条目、无 start_cmd 形态 | 缺口（Q5） |
| tts.py | 同 asr 形态（`/health`+health_url 覆盖；conda+start_cmd；超时 180s）；OpenAI 兼容音频端点面 | 同 asr | 缺口（Q5） |

## 2. vllm/sglang 包化发射域（IF `process_manager/vllm.py` 387 行、`sglang.py` 162 行）

- **argv 构造**：typed 配置字段→flags（serve 路径/模型名/显存占比/并发/KV dtype）；kv offload 与 allocator 扩展互斥自动处理；sleep_mode 注入旗标 + dev-mode 环境守卫（extra_env 覆盖即配置错误）；extra_env 按 YAML 注入。conda 形态二进制路径解析（env bin 前置 PATH）。→ AF：launch.argv 全用户声明，无 typed 构造（有意差异，npm 不另写调度）；包化后由 manifest typed 字段生成 argv（5b 桥已定）。
- **GPU 映射/容器化**：docker run `--gpus all`、`--ipc=host`、ulimit memlock/stack、loopback 端口发布（宿主只回环）、权重目录只读挂载 + 模型库整体 ro + HF 缓存可写、管理 label；受管形态设备白名单 `--gpus device=<id 列表>`（非法 spec 拒绝）。→ AF：无容器发射（5b 范围）；白名单/挂载语义未收（Q2/Q3）。
- **模型路径解析**：统一模型库基目录拼接，docker 侧双挂载（原路径 + /models ro）。→ AF：无路径解析面（5b 原地引用语义承接）。
- **就绪语义**：启动后 poll 立即退出检测（错误带日志尾 2000 字符）→ HTTP `/health` 等待（timeout 可配）→ **超时=stop 引擎 + 报 timeout**。→ AF：端口可连即提交（**A-1**）、无立即退出检测/日志尾（**A-3**）。
- **stop**：killpg SIGTERM 逐秒等→SIGKILL→僵尸收割→**GPU idle 等待（fail-closed）**→端口兜底清理（fuser -k/lsof）；PID 复用校验（/proc cmdline 子串）。→ AF：SIGTERM(10s)→SIGKILL(5s)→收割 + 端口释放**只记 note 不动作**；GPU idle 等待、端口兜底、cmdline 校验未收。判定：cmdline 校验≈AF 端口+PID 双匹配（等价）；GPU idle 等待→缺口（Q6）；端口兜底清理与 AF「foreign 拒杀」红线冲突=**有意差异**。
- **sleep/wake**：L2 `/sleep?level=2` + `/is_sleeping` 查询；wake=杀进程冷重启（引擎 L2 唤醒缺陷的工程规避）。→ AF：sleep 端点/wake=stop+start 已收且注释明引基线；`/is_sleeping` 查询未收（小，随 Q3）。
- sglang 专属：容器名缺失时 `docker ps` 按名前缀+端口扫描兜底 stop；stop 后 wait_gpu_free fail-closed。→ 归 Q3。

## 3. ComfyUI 包化域（IF `process_manager/comfyui.py` 279 行 + `models.d/comfyui.yaml` + `scripts/switch_comfyui.sh`）

- **发射双形态**：native（conda env python + main.py，`--listen 0.0.0.0 --port` + extra_flags + CUDA 运行时 LD_LIBRARY_PATH 注入 + env bin 前置）与 legacy bash 脚本（脚本路径安全校验：绝对路径且限 /home 之下）；启动后 poll 退出检测（6×0.5s）→ 健康等待 120s → 超时 stop。
- **stop**：killpg 优雅→SIGKILL→GPU idle 等待；PID 复用校验；pgrep/pkill -f 兜底（目录限定转义）+ 端口兜底。
- **声明形态**（models.d/comfyui.yaml）：`type: comfyui`、gpu_role=shared（与 exclusive 引擎共存）、独立端口、health_url=/system_stats、健康超时 180s、示例扩展旗标。switch_comfyui.sh：**已标 DEPRECATED 的 CLI 薄包装**（直通 iff start/stop/status）——历史遗留，AF 无需吸收。
- AF 现状：无图像引擎任何面（发射/健康/路由/图像台账）；probe_health 端点集不含 /system_stats（A-2 关联）。
- 判定：**缺口**（Q4）。软件面（stub 工作流）可先行，真机归 I1 窗口（B6-6 已解除延期，届时另约）。

## 4. Docker 发射与镜像治理域（IF `process_manager/ninfer.py` 471 行 + `image_manager.py` 353 行；与 5b 交叠）

- **ninfer 发射语义**（现网唯一真实容器引擎，5b 直接对标对象）：detached `docker run -d --rm`（attached 客户端随网关陪葬的生产教训在案）；显式 `ensure_image_pulled`（拉取失败即中止，不给隐式重拉）；权重目录 ro 挂载、loopback 发布（容器内 0.0.0.0:8080→宿主 127.0.0.1:port）；立即退出观察窗（3s 内按名探活，快退带抢 `docker logs` 尾诊断）；**三态收养**（健在健康→收养零冷启；年轻未就绪→宽限等待 1200s 覆盖长冷加载；年老/镜像变更→重建）。
- **容器所有权凭据**：管理 label + per-pack 所有权 label 双层；受管启动三重身份核对（pack label → 镜像钉版 → 启动后 `.Config.Image` 复核），不匹配即 runtime_identity_mismatch 拒绝、外来容器零接触。
- **受管设备白名单**：gpu_devices 必须来自持久化所有权段（缺失/非法一律拒绝，绝不默认 device 0）；包域唯一可写挂载（包内 cache 目录，host 侧先建）。
- **image_manager**：显式拉取台账（`image_ledger.json`：repo:tag + pull 时 repo digest 双键——防 tag 重指向误删；锁串行 + revision 计数）；受管容器运行时 label（镜像 label 不可事后补写）；作用域 prune 纪律（只删台账内、无配置引用、digest 复核匹配；绝不全局 prune）。
- AF 现状：无 docker 面；5b 设计（Docker 发射器/container_id 账本/probe_health 容器探活/docker stop 收敛）已覆盖发射与账本主干；**未覆盖**：镜像拉取台账与 digest 键、受管 label 双层、三态收养语义（AF adopt=显式人工动作；容器天然存活于网关重启，收养语义必须裁决，否则重启即停旧容器=复刻 IF 15 分钟冷启事故）、prune 纪律。
- 判定：5b 主干在排；台账/收养/身份凭据为 5b 定稿时应并入的基线语义（记 Q2 残余清单，不另开域）。

## 5. 观测与 GPU 治理域

| 模块 | 是什么 | AF 有无等价物 | 判定 |
|---|---|---|---|
| gpu_state.py (399) | GPU 状态机：实际 GPU 进程/端口扫描 vs 状态库对账、孤儿 PID 检测、死 PID 恢复、VRAM 占比、force_reset | reconcile 仅账本 PID+端口对账；无 GPU 进程扫描/孤儿检测/force reset（reset=停自有+清账本） | 缺口（Q6） |
| gpu_lock.py (90) | flock 跨进程 GPU 互斥（进程死自释放、可重入、超时获取） | gateway.lock 单实例 + 进程内生命周期互斥上位；无设备级跨进程锁 | 有意差异为主；「网关外 GPU 用户」共管面记 Q6 |
| process_manager/base.py 公共件 | 端口兜底清理、PID 复用校验、GPU idle 等待（缓存 idle 基线 7 天 TTL + 忙时不落盘 + 阈值带、fail-closed）、CUDA 状态清理（gpu-reset→PM toggle→-r，前置空闲） | 均无 | 缺口（Q6） |
| anomaly_collector.py (81) | 线程安全环形缓冲异常事件（category/severity/cause/上下文） | observability.py 同款环形缓冲 + totals + /metrics 计数 | 等价 |
| monitor_report.py (579) | 统计口径纯函数：滚动窗口分桶（1h/24h/7d/30d）、(location,provider,模型) 身份契约 | aggregate_metrics 有窗口聚合（1h/24h/7d/all；by_model/by_status/p50/p95）；缺 30d 与 location 维度 | 部分等价（随 Q6 顺带对齐） |
| metrics_aggregator.py (476) | 后台线程从请求日志队列实时消费的内存滑动窗口 + 启动回填 | 请求即记 + 查询时聚合（拉式）——能力等价、架构有意差异 | 等价（有意差异：无后台线程） |
| prometheus.py (216) | Prometheus 文本解析 + 各引擎共用指标收集器（KV 用量/running batch/吞吐 EMA/TTFT/TPOT 直方图派生） | 只渲染自身 /metrics，**不采集引擎 /metrics** | 缺口（Q6 核心：引擎指标采集） |
| power_stats.py (263) | GPU 板卡功耗 60s 采样落库（90 天）、小时/天/周/月分桶、梯形积分 kWh + 常量电价累计 | 无 | 缺口（Q6 尾/独立小 patch） |

## 6. 发现与调优域

- **model_discovery.py (259)**：本地模型扫描（通用权重目录 config.json→vllm 型、gguf→llama_cpp 型、外部 daemon 已拉模型清单、图像模型子目录）+ 自动生成声明 YAML。AF：无本地扫描，engines.json 全手写 + catalog 安装。判定：缺口（Q7；公开仓需目录白名单/脱敏，扫描面不得夹带真实模型名）。
- **cloud_discovery.py (1415)**：provider 预设 + GET /models 自动发现 + CloudModel 注册表（能力属性手动合并优先）+ 后台轮询线程 + enable/disable + 手动添加/规格更新 + alias 校验。AF：cloud.py 手动 provider/预设 + `/admin/cloud/discover` 同步拉取（内存候选 + include_pattern 过滤）+ test/provider-models/alias 端点；裁剪声明「无后台轮询」。判定：**部分等价**——能力属性合并、enable/disable 持久化、后台轮询为残余缺口（Q7 小项）。
- **tune.py (438)**：场景预设调优编排（场景侧车 + 应用层 overlay + 引擎四钩子；失败还原上一次应用层条目）。AF：无。判定：缺口（Q8；前置=引擎参数化/适配器钩子面落地）。
- **jobs.py (124)**：控制面长任务注册表（202+轮询、协作取消、终态 50 条上限）。AF：无（packs 安装=进程内线程+状态机落盘，无轮询 job 面）。判定：缺口（Q7 前置件；仅当发现/调优域需要长任务时落地）。

## 7. 基准与宿主仪表盘

- **benchmarks/（8 文件）**：离线基线性能脚本 + 汇总文档。AF：无。判定：缺口但**非产品能力**——建议不进 npm 包，方法学以文档引用保留（Q8 可选）。
- **dashboard/（约 40 文件）**：IF 宿主岛 dashboard（fragments/js/echarts）。AF：独立控制台已覆盖该面（A05 闭合）；宿主岛非 npm 产品面。判定：不适用。

## 8. A 类候选——已实现但与冻结基线语义不一致（0.1.17 闭合候选）

交叉核对面：AF engines.py/packs.py/server.py vs IF process_manager 公共语义与 §1.1 既有验收判据。

- **A-1 start/switch 提交判据（最高优先）**：IF start 等待引擎 HTTP 健康端点 200 至可配超时，**超时=stop 引擎并报 timeout**（switch 随之失败/回滚）；AF `_wait_ready` 端口可连即提交，probe_health 可停留在 starting，switch 亦然——数据面在模型未就绪时即可接流。这与 completion doc §1.1 阻断行「在时限内就绪才提交切换，超时恢复旧模型」的既定验收判据不一致（5a 只钉了三态呈现与回滚矩阵，未改提交判据；池 local 候选按 ownership 门控、健康三态不入 runtime view=已裁决的块6 受控增量，不在本条）。闭合建议：start/switch 在 ready_timeout 内要求 probe_health==healthy（或明文裁决现状为有意差异并改 §1.1 判据）；stub 可验、无新依赖。
- **A-2 探活端点集硬编码**：AF probe_health 固定 `/health`、`/v1/models`；IF 每引擎端点不同且 spec 支持 health_url 覆盖（/system_stats、自定义路径等）。AF 通用 spec 无 health_url 字段→该类引擎健康恒判 starting。闭合建议：spec 增可选 health_url（有则优先，兜底列表保留），validate 同步；stub 可验。
- **A-3 启动早期退出无检测、失败无日志尾**：IF 启动轮询 poll 立即退出（错误带日志尾 2000 字符）；AF 端口永不监听时等满 ready_timeout 才报 StartFailed，且错误不带 `logs/engines/<id>.log` 尾部——失败语义（快失败+可诊断）不等价。闭合建议：等待循环内 poll 进程句柄 + 失败附日志尾；纯 stub。
- 记为有意差异、不列 A 类：stop 后不做端口持有者兜底击杀（AF foreign 拒杀红线 R2）；探针 fail-visible 优于 IF 吞异常（AF 明引教训）；adopt 仅显式（R2 修订）；typed argv 不由网关构造（npm 不另写调度，包化后由 manifest 承接）。

## 9. 0.1.18+ 队列拆分建议（B 类缺口，按域分组）

| 序 | 域 | 范围 | 依赖 | 建议优先序与理由 |
|---|---|---|---|---|
| Q1 | 生命周期等价收口 | §8 A-1/A-2/A-3（若 0.1.17 未闭合） | 无（纯 stub） | 最高；小改、消除与 §1.1 判据的偏差，是后续所有引擎域验收的地基 |
| Q2 | Docker 发射残余 + 镜像治理 | 镜像拉取台账（digest 双键）、受管 label 双层与三重身份核对、容器三态收养裁决、作用域 prune 纪律；NInfer 参数面（并发/KV/MTP/media） | 5b（0.1.17 发射器+包化）先行 | 次高；是全部包化域的前提，收养语义不裁决将复刻冷启事故；NInfer 真机签收随 L1 窗口 |
| Q3 | vllm/sglang 包化域 | 两引擎 manifest 条目 + typed argv 生成、GPU 映射（all/白名单）、模型库 ro 挂载、容器 stop 语义、/is_sleeping | Q2 发射器与 manifest 桥 | 第三；主力框架引擎，GPU 真机依赖最高（冷加载/显存归还），建议与 Q2 共享 L1 窗口省卡时 |
| Q4 | ComfyUI 包化域（图像） | comfyui 发射（native 形态优先）、/system_stats 健康、图像路由与台账、shared 共存语义 | Q2（容器形态）或进程发射即可起步 | 中；软件面（stub 工作流）可先行不占卡，真机归 I1 窗口（B6-6 解除延期后另约）——窗口独立是其排 Q3 之后的理由 |
| Q5 | asr/tts 包化域 | start_cmd 形态、conda env、health_url、预热超时 | Q1（health_url 语义）、Q2 | 中低；发射面与 Q3 同型复用度高，无独立硬窗口（可搭 Q3 窗口顺验） |
| Q6 | 观测与 GPU 治理域 | 引擎 /metrics 采集（Prometheus 解析+TTFT/TPOT/KV）、stop 后 GPU idle 等待、GPU 进程扫描对账/孤儿检测、CUDA 状态清理、功耗时序、30d 窗口 | 无真机依赖（nvidia-smi/引擎指标可 stub） | 建议插在 Q3 之前或并行：纯软件、且为真机窗口提供验收取证面（指标即证据） |
| Q7 | 发现与长任务域 | 本地模型扫描→声明生成（脱敏白名单）、云能力属性/enable-disable 持久化/后台轮询、jobs 注册表 | 无 | 靠后；手动声明+手动发现已可用，价值为便利性；jobs 仅作 Q7/Q8 长任务前置 |
| Q8 | 调优与基准域 | tune 场景预设（引擎四钩子）、基准脚本方法学 | Q2/Q3 参数面与钩子 | 最后；依赖引擎参数化落地，benchmarks 建议只留方法学文档 |

排队原则：Q1（0.1.17 内）→ Q2（紧随 5b）→ Q6/Q3（软件先行、真机合并窗口）→ Q4/Q5 → Q7/Q8。每域一个 patch（0.1.18 起按合入序定版）；真机依赖域（Q2 签收/Q3/Q4）须 L1/I1 窗口授权，软件面验收一律隔离 stub 先行。

## 10. 计数与取证

- 盘点计数：适配器 9 文件（含双适配器 ollama.py）+ process_manager 3 个指定文件（base/ninfer 作公共语义参照）+ 声明/脚本 2 + 其余能力面 14 项（含 benchmarks/、dashboard/ 两目录）≈ 28 个盘点单元；判定分布：等价 4（anomaly/aggregator 架构等价/dashboard 不适用/switch 脚本弃件）、有意差异 5、部分等价 2（monitor_report/cloud_discovery）、A 类 3、其余均为 B 类缺口并归入 Q2–Q8 七个域。
- 取证方式：全部结论出自 IF 冻结树对象只读读取与 AF worktree 现码直读；无运行时探测、无端口访问；本文可直接作为 T1 报告原排除项分册与 0.1.18+ 排队输入。

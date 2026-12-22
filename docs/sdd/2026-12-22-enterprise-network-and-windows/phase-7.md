# Phase 7 · Windows x64 原生运行与守护

[决策](plan.md) · [任务](tasks.md) · [验收](acceptance.md) · [交付门禁](release-plan.md)

目标为 Windows 10/11 x64 普通登录账户使用同一 npm 产品。CLI 是管理入口，Go Supervisor 管理网关进程，Python Gateway 处理业务，U2 负责升级事务。Task Scheduler 仅触发登录启动。系统服务 SCM 留待后续评审。

## WIN1

### 构建与目录

1. 审计 `scripts/build-product.mjs` 的平台表、运行时来源、归档清单、可执行文件检查和体积预算。锁定与现有网关兼容的 Windows CPython x64 来源、许可证、版本和 SHA256。先独立核验发布方摘要。禁止运行时联网下载或任意回退至 PATH。
2. 在 `packages/product/bin/lib.cjs` 增加 win32+x64 映射及 Windows 专用 python.exe 解析。验证 sys.path、隔离启动、SQLite、ssl、内置 vendor、模板和控制台资产。保持原有两平台分支。Node、Go、Python 工具链均需在指定 Windows 版本实测再冻结。
3. 同一 npm tgz 增加 Windows 资源，最终原件按原协议构建。检查归档完整性、路径穿越、绝对路径、重解析点、大小上限、大小写冲突和保留名。并发解包只允许一个写者，临时目录校验后在同卷提交，最后写完整标记。中断只清理已验证归属的临时目录。
4. 复用既有显式 root 解析。Windows 新装默认建议 `%LOCALAPPDATA%\AtlasFabric`，用户显式根优先。已有数据根存在歧义时提示选择，禁止静默迁移或新建空配置。首期仅本机磁盘。拒绝两个路径别名重复接管同一根。

| 相对根目录 | 内容及所有权 |
| --- | --- |
| runtime/versions/<version>-<digest>/ | 同代 Python、网关、控制台与版本清单，已激活目录只读使用 |
| runtime/active.json | 当前和上一代标识、摘要、事务 ID。路径从已验证清单推导 |
| supervisor/ | 独立于 npm prefix 的宿主及版本清单，升级网关时保留运行中宿主 |
| state/、logs/ | 监督状态、重启窗口和滚动日志。现有 gateway.lock、launcher.json 沿用既有位置 |
| 既有配置、凭据、备份 | 沿用原目录和 schema，受当前用户 ACL 约束，禁止写入 npm 安装目录 |

WIN1 只放行运行时准备、导入自检和只读诊断。网关启动在 WIN2 安全进程与锁适配通过后开放。中间版本向用户明确当前能力。

## WIN2

### 平台抽象与停机

- 审计 `locking._pid_alive`、`engines.py`、`__main__.py` 和 `bin/atlasfabric.cjs`。Windows 禁止用 Python os.kill(pid, 0) 探活，禁止套用 killpg、POSIX 权限及信号退出。参考 [Python os.kill](https://docs.python.org/3.11/library/os.html#os.kill)。
- 用受限进程句柄读取创建时间和退出状态。身份包含用户 SID、规范化 root、进程创建时间、PID、实例随机标识及可执行路径。句柄拒绝访问视为 unknown，阻止清理或结束进程。锁文件只作证据，配合按 SID/root 隔离的操作系统互斥。禁止凭 PID、端口或陈旧文件单独杀进程。
- 创建配置、令牌、日志与控制对象时限制 ACL，禁止其他普通账户读写。对不安全的既有根报告修复动作。以参数数组启动固定程序，禁止拼 shell 命令。保留当前 CLI 的 root、port、无托盘及结构化返回语义。
- 在 Gateway 增加同用户受保护的本机命名管道管理端，支持 status、drain、shutdown。仅本机连接，限制 DACL，校验调用者 SID、实例挑战与目标代，拒绝重放和超长帧。控制令牌不放进命令行、日志或普通 HTTP 状态。WIN2 由 CLI 直接控制，WIN3 起由宿主管理网关控制端。
- start 顺序为核验根和活动代 → 互斥 → 启动 → 检查 /healthz、/api/status、锁归属和实际版本 → 写 launcher 状态。stop 先验证归属，停止接收并排空，等待退出后核对端口与锁。超时时仅对已证明归属且仍持有同一句柄的进程执行受控清理。无法证明则返回冲突并保留现场。
- 本机推理引擎或托盘适配缺失时显示能力不可用。WIN2 开放手动 start/status/stop/restart/doctor，说明尚无崩溃拉起。禁止启动未适配的 Unix 辅助程序。

## WIN3

### 监督和通信

Go 宿主源码建议放在 `packages/product/supervisor/`，随产品锁定 Go 版本、依赖与编译命令，构建 Windows x64 PE 并记录摘要。壳进程和活动版本解耦。宿主持有独占根锁、子进程句柄和 [Job Object](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)。仅纳入自己创建的子进程。验证宿主崩溃和已有外部 Job 限制下的行为，分配失败不得留下无主子进程。

管理管道按当前用户与 root 摘要隔离。请求包含 protocol_version、request_id、action、expected_instance 和受限参数。响应包含状态、实际运行版本、启动代、最近错误码和下一重试时间。状态类命令只读，变更按 request_id 幂等，重启后先对账。拒绝未知动作、任意程序路径、跨用户请求和版本不兼容。仅 U2 已登记且核验过的任务可进入和退出维护。

| 现态与事件 | 动作 | 目标状态 |
| --- | --- | --- |
| stopped + 显式 start | 持久化 desired=running，创建一代子进程 | starting |
| starting + 健康及归属通过 | 登记真实 PID、创建时间、版本 | running |
| running + 本机健康连续异常 | 检查进程、控制通道和端口归属，停止重复拉起 | degraded |
| degraded + 恢复 | 清除健康失败计数 | running |
| 启动失败、异常退出或确认卡死 | 确认旧实例已退出并持久化失败窗口 | backoff 或 failed |
| backoff 到期 | 再查 desired、维护标志及实例是否存在 | starting 或 stopped |
| 任意运行态 + 用户 stop | 先记 desired=stopped，取消重试，排空并核实退出 | stopped |
| running + 已授权维护 | 持久化任务 ID，交出普通重启权 | maintenance |
| maintenance + 任务恢复或提交 | 核对活动代和期望状态，仅按事务指令启动 | starting、stopped 或 recovery_required |
| failed + reset | 清空故障窗口，保留最近诊断，等待显式 start | stopped |

建议健康间隔 10 秒，单次 3 秒，连续 3 次失败进入 degraded。启动宽限 30 秒，停止排空默认 30 秒，升级采用 U2 剩余预算。5 分钟内最多自动重启 5 次，依次等待 1、2、4、8、16 秒。第六次需要重启时进入 failed。连续健康 10 分钟清除退避级别。使用单调时钟计时，持久化窗口用于宿主重启恢复。权限拒绝、端口冲突、配置错误直接报告并停止重试。

上游 407、模型冷却、断网均不构成本机死亡。监督进程自身退出后由下一次显式 start 或已授权登录触发恢复，首版不承诺独立宿主常驻自愈。新增 `atlasfabric supervisor status|logs|reset`，日志脱敏、限量轮转，建议每份 5 MiB、最多 3 份。

## WIN4

### 登录与代理

- `atlasfabric autostart enable|status|disable` 管理当前 SID 和 root 唯一的[登录触发任务](https://learn.microsoft.com/en-us/windows/win32/taskschd/logontrigger)。默认关闭，当前用户最低权限，固定宿主绝对路径和独立参数，禁用任务运行时长强制停止。重复启用幂等，禁用只撤销本产品匹配任务。组织策略拒绝时提示继续手动启动。
- 用户 stop 抑制本会话重启。若自启动仍开启，下次新登录按授权启动。维护、failed 和 recovery_required 优先阻止自动启动。多会话并发由同一用户根锁仲裁。退出托盘仅退出 UI，停止网关需独立操作。
- 由当前用户托盘通过管理管道显示实际版本、状态、上次故障和代理来源。手动启动继承发起环境，登录任务读取其进程实际环境。禁止把临时代理值复制到任务参数、注册表或日志。运行中宿主重新拉起子进程仍使用宿主快照。要采用新环境必须重建宿主并保留 desired 和维护状态。
- N1–N4 同样适用。environment 下缺变量时报告 blocked，本机控制、健康检查不经过企业代理。manual 按本机凭据加载。验证注销再登录、中文路径、有空格的安装路径、任务迁移与撤销。

## WIN5

### 升级和断电恢复

1. 复用 U2/U3 的任务 ID、精确确认、授权与旧包保留。核对源/目标包摘要、数据双向兼容、控制协议、Supervisor 最低版本、可用空间、目标 ACL 和代理策略兼容。宿主协议不兼容时在停机前拒绝，首版禁止在线覆盖运行中的宿主。
2. 同卷准备不可变新目录并自检，保留旧代。记录切换意图，取得维护锁，排空旧网关，完成有效备份并确认退出。长任务独立于发起 CLI、托盘和 npm prefix。禁止就地删除正在使用的 Python、DLL 或控制台文件。
3. 临时写入并刷盘后原子替换 active.json，指针携带事务 ID。启动指定新代，核对实例归属、健康、CLI 包版本、运行时 marker、控制台构建号及模拟推理。新进程验证完成后提交，清理仅涉及已释放且超出保留策略的版本。
4. 中断恢复先读事务、指针、实际进程和校验清单。切换前仍为旧代则保留旧代并撤销未生效准备。已指向新代但未提交则先复验。验证失败且兼容证据有效时按同一事务回退一次，恢复旧包、指针和必要快照后复验。指针损坏、身份分歧或回退失败进入 recovery_required，保留两代，禁止循环重试。
5. 卸载演练在隔离根先撤销登录任务、停止托盘和宿主、核对句柄释放，再卸载 npm 包。默认保留用户数据，重装后验证可读。只有用户明确选择清除时才处理已核实归属的数据根。

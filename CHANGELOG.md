# Changelog

所有对外可见变更记录于此。格式参照 Keep a Changelog；版本遵循
`@atlaswork/*` **0.1.x 只升 patch 位**（次/主位冻结；确需大改走 D11 出口——
届时单次破例升 minor 须用户明示裁决）。`BREAKING` 变更顶格标记。

## [0.1.87] - 2027-01-02

- 修复 Ubuntu/Linux 原生托盘助手（`contrib/linux/af-tray-helper.c` → `contrib/linux/af-tray-helper`）在 GNOME AppIndicator（`ubuntu-appindicators`）下启动即崩溃与菜单项空白缺陷：
  - 修复 `layout_node` 与 `GetGroupProperties` 将 `g_variant_builder_end()` 返回值误传给期望 `GVariantBuilder*` 的 `g_variant_new`/`g_variant_builder_add` 导致的 `GLib-ERROR` 崩溃；
  - 修复 `GetLayout` 返回签名（`(uv)` → `(u@(ia{sv}av))`）、补齐非根菜单项属性（`type`/`label`/`enabled`/`visible`）、修复 `Event` 4 参解包（`(i&s)` → `(i&svu)`）并新增 `EventGroup` 与 `menu_vtable` 属性 getter（`Version`/`TextDirection`/`Status`/`IconThemePath`）；
  - 为 `StatusNotifierItem` 内嵌 22×22 ARGB32 三态状态圆标（`IconPixmap`：运行绿/降级琥珀/停机红，深浅色顶栏零外部主题依赖）、补齐 `ToolTip`/`Activate` 并经 `g_bus_watch_name` 监听 `org.kde.StatusNotifierWatcher` 实现 GNOME Shell 重启自动重注册；修复 `push_state_to_dbus` 空总线判空与 JSON `\uXXXX` BMP UTF-8 解码；
  - 于 `vince-pc`（gcc 15.2.0）双独立编译验证 SHA-256 逐字节一致（`7e8a860a…aaf2`），同步更新 `contrib/linux/af-tray-helper.sha256`、`build-info.json` 与 `scripts/native-allowlist.json`；实机通过 GNOME D-Bus 全链路验证（零 GLib 警告/零崩溃）。
  - Linux `copy_api_base` 托盘动作补齐 `wl-copy` / `xclip` / `xsel` 自动回退。

## [0.1.86] - 2027-01-02

- 本地推理 LLM 模型显式纳入模型池管理（`pool_managed`，默认 `false`，配置与运行可用态分离）：
  - **引擎配置与校验（`engine_handlers.py` / `LocalWorkbench.tsx`）**：新增可选布尔字段 `pool_managed`（默认 `false`，仅 `task=llm` 允许开启，非 LLM 任务如 `embedding`/`rerank`/`vl` 拒绝开启）；本地推理工作台新增独立开关「纳入模型池管理（供多 Coding Agent 编排）」，仅切换该项立即生效且无需重启引擎，引擎列表同步显示「已入模型池」徽标。
  - **模型池目录与前后端键名对齐（`server.py` / `api/pools.ts` / `CandidatePicker.tsx`）**：修复 `GET /admin/pools/catalog` 仅返 `engines` 而控制台只读 `local` 导致本地模型永远无法选入模型池的问题（后端同时返 `engines`/`local` 双键，控制台统一兼容双键读取）；目录严格仅列出已配置可启停、且显式 `pool_managed=true` 的 `task=llm` 本地引擎，**无需预先启动上线**即可在停机态被选入并编排进模型池。
  - **运行时排除与编排引导（`pools.py` / `PoolsWorkbench.tsx` / `PoolEditorPanel.tsx`）**：引擎显式关闭 `pool_managed=false` 时保留既有 `pools.json` 不破坏配置，运行时路由与 dry-run 以明确原因码 `local_not_pool_managed` 排除并回退到下一候选；池编辑器混排本地与远端但未开「跨来源回退」时给出非阻断提示。

## [0.1.85] - 2027-01-02

- Phase 7 WIN5 Windows 原子自升级、断电恢复、单次回退与干净卸载演练落地（FR-35 / T-35 / AC-35 / AC-35b / AC-35c）：
  - **Go Supervisor 切代协议完备（`packages/product/supervisor/` → `contrib/windows/af-supervisor.exe`）**：升级至 `0.1.85`，开放 `capabilities.generation_switch=true` 与受控 `switch_generation` 动作（仅已授权维护事务 `job_id` 可调用，严格校验 `<root>/runtime/versions/<id>` 清单与 `.complete`，绝不接受任意路径）；`enter_maintenance` 支持 `drain_child` 排空旧网关而不改写 `desired`；`exit_maintenance` 区分已健康新代直接收敛 `running`、维护期用户 `stop`（`desired=stopped` 收尾停服）与 `recovery_required`（锁定禁自启与禁 `reset`）。
  - **U2/U3 Windows 升级执行器接线（`packages/product/bin/upgrade-win.cjs`、`upgrade-plan.cjs`、`upgrade-handlers.cjs`、`upgrade-worker.cjs`、`upgrade-drive.cjs`、`upgrade-supervise.cjs`、`upgrade-jobs.cjs`、`atlasfabric.cjs`）**：
    - `upgrade-plan.cjs` 放行 `win32-x64`；`upgrade-supervise.cjs` 禁止在 Windows 生成 systemd unit；`upgrade-worker.cjs` 预检接入 Windows 宿主能力握手，旧宿主（缺 `maintenance` 或 `generation_switch`）在进入维护前拒绝并保持零停机（AC-35b）；
    - 同卷隔离准备不可变新代目录 `<root>/runtime/versions/<ver>-<digest>/`，绝不就地覆写或删除旧代锁定中的 Python/DLL/EXE/控制台或运行中宿主；`runtime/active.json` 携 `transaction_id` 经 `fsync + rename` 原子切换，同事务崩溃恢复零重复写指针与零二次安装（AC-35c 断点①）；
    - `committed` 落盘后严格不可逆，`finalize` 失败保持 `committed` 与 `rollbackCount=0`，修复续办仅执行 `finalize`、清维护标记并尊重维护期 `stop`（AC-35c 断点②）；提交前验证失败执行单次回退恢复旧包/旧指针并复验，指针损坏或双重失败转 `recovery_required` 保留两代；
    - 新增 `atlasfabric supervisor shutdown`（仅无维护且子进程已退时释放宿主，只读 `status` 绝不唤醒宿主）；修复 Windows `fsyncPath(dir)`、`spawnNpmSync`（零 shell 直调 `npm-cli.js`）与 `upgrade_discovery.py`/`upgrade_submit.py` Windows 平台识别。
  - **Windows 11 实机验收与诚实台账（`scripts/acceptance/product-windows.ps1 -Stage WIN5`）**：补齐隔离双版实机升级（锁定旧代 `python311.dll`）、AC-35b 旧宿主拒切、AC-35c 双断点与停服尊重、单次回退与损坏指针 `recovery_required` 以及完整卸载重装保数据演练；按 `release-plan.md` 分列实现隔离验收与正式渠道跨版待验项。

## [0.1.84] - 2027-01-02

- Phase 7 WIN4 Windows 登录计划任务自启动、原生系统托盘与 N4 企业代理对齐落地（FR-34 / T-34 / AC-34a–d）：
  - **当前用户登录触发计划任务（`atlasfabric autostart enable|status|disable` + `supervisor/autostart.go`）**：按当前用户 SID + 规范 root 唯一命名 `AtlasFabric-Logon-<sid_hash>-<root_hash>`，以 `LeastPrivilege`（免管理员权限）、`ExecutionTimeLimit=PT0S`（禁用超时强杀）、固定绝对路径 `<root>\supervisor\af-supervisor.exe` 与独立参数 `logon-start --root "..." --port N` 幂等注册单任务；XML 与注册表零代理值、零凭据；组织策略拒绝时返回 `autostart_policy_denied` 与手动启动指引，`disable` 仅撤销本产品匹配任务；
  - **会话内停服与登录自启分离（Win32 `TokenStatistics` 登录会话 LUID / AC-34d）**：`RequestStop` 持久化当前登录会话 LUID，`logon-start` 在同会话重试时保持停止（`suppressed_by_same_session_stop`），在新登录会话且非 `maintenance`/`failed`/`recovery_required` 时按授权拉起（同会话幂等最多一代），`disable` 后下一次登录零拉起；
  - **Windows 原生系统托盘（`supervisor/tray_windows.go` + `atlasfabric tray [quit]`）**：基于纯 Win32 `Shell_NotifyIconW` / `user32.dll` 零外部依赖实现，经受保护宿主管道实时展示版本/状态/最近故障/代理来源，菜单动作（打开 WebUI、复制 API 基址、启停重启、退出托盘不杀网关）全走受保护管道，无交互桌面（SSH/服务会话）自动检测并优雅降级（`no_interactive_desktop`）；
  - **N1–N4 企业代理 Windows 对齐**：手动启动继承终端环境快照、登录任务继承登录会话环境、本机健康与管道直连零代理，验证 `environment` 缺变量 `blocked`、`manual` 受限 ACL 凭据落盘以及 `doctor`/日志/计划任务 XML/S1 `config export` 零敏感泄露；扩展 `scripts/acceptance/product-windows.ps1 -Stage WIN4` 覆盖 AC-34a–d 实机验收。

## [0.1.83] - 2027-01-02

- Phase 7 WIN3 Windows Go Native Supervisor 守护进程、Job Object 子进程托管与受保护管理管道落地（FR-33 / T-33 / AC-33a–d）：
  - **零外部依赖 Go Native Supervisor（`packages/product/supervisor/` → `contrib/windows/af-supervisor.exe`）**：采用 Go 1.26.11 纯标准库确定性交叉编译为 `windows/amd64` 静态 PE（SHA-256 锁入 `scripts/native-allowlist.json`，仅随 `win32-x64` 运行时树打包并独立部署至 `<root>/supervisor/`，解耦 npm prefix 且升级期不覆盖活跃宿主）；
  - **独占根锁、Job Object 与受保护命名管道**：按当前用户 SID + 规范 root 持有独占 Win32 命名互斥体，以 `CREATE_SUSPENDED | CREATE_NO_WINDOW` 启动网关并先绑定 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` Job Object 再恢复执行（分配失败立即清理零无主子进程）；冻结协议 v1 管理管道（`\\.\pipe\atlasfabric-sup-...`，`PIPE_REJECT_REMOTE_CLIENTS` + 用户 DACL + `ImpersonateNamedPipeClient` SID 校验 + 64 KiB 分配前截断 + 单次挑战 HMAC + `request_id` 幂等与冲突拒收 + 禁止任意程序路径）；
  - **监督状态机与脱敏轮转日志**：覆盖 `stopped/starting/running/degraded/backoff/maintenance/failed/recovery_required` 全态；10s 健康探活（强制直连回环不走代理，连续 3 次失败进 `degraded` 不误杀）；5 分钟内最多 5 次崩溃自动拉起（`1/2/4/8/16s` 退避，第 6 次入 `failed` 跨宿主重启持久化保留，仅 `reset` 可清且无权清 `maintenance`/`recovery_required`）；10 分钟连续健康清退避级别；配置错/端口冲突/锁冲突直接 `failed` 零重试；退避期 `stop` 优先落盘 `desired=stopped` 后零拉起；维护期断服零普通恢复；`<root>/logs/supervisor.log` 5 MiB × 3 份脱敏轮转；
  - **CLI 宿主管理与 WIN2 平滑交接（`packages/product/bin/win-supervisor.cjs`、`atlasfabric.cjs`）**：新增 `atlasfabric supervisor <status|logs|reset>`；Windows `start`/`status`/`stop`/`restart`/`doctor` 接入宿主管道；遇在场 WIN2 手动实例须显式 `--handoff` 排空停净后才移交宿主托管（拒绝收编未知 PID），并发双会话 `start` 由 OS 互斥仲裁最多产出一代实例；扩展 `scripts/acceptance/product-windows.ps1 -Stage WIN3` 覆盖 AC-33a–d 全量实机验收。

## [0.1.82] - 2027-01-02

- Phase 7 WIN2 Windows 安全进程身份、操作系统互斥、ACL 加固、受保护命名管道控制面与手动生命周期落地（FR-32 / T-32 / AC-32a–d）：
  - **Windows 平台原语层（`packages/product/gateway/atlasfabric_gateway/win_platform.py`）**：基于标准库 `ctypes` 封装 Win32 `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`、`GetExitCodeProcess`、`GetProcessTimes`、`QueryFullProcessImageNameW` 与 `TokenUser` SID 身份探测（`ERROR_ACCESS_DENIED` 恒为 `unknown`，严禁当死进程或误杀）、持同一句柄复核四元组身份（`pid`/`creation_time`/`sid`/`exe_path`）后的受控终止、按 SID+规范 root 隔离的操作系统命名互斥体（`Local\AtlasFabric-gw-...`）、基于 `SetNamedSecurityInfoW` 的 `D:P` 禁继承 ACL 收紧（仅当前用户 SID + `SYSTEM`）与既有根只读审计修复指引；
  - **受保护本机命名管道管理端（`WinControlPipeServer` + `ControlProtocolEngine`）**：`\\.\pipe\atlasfabric-gw-...` 启用 `FILE_FLAG_FIRST_PIPE_INSTANCE`、`PIPE_REJECT_REMOTE_CLIENTS`、用户专属 DACL、`ImpersonateNamedPipeClient` 校验调用者 SID、64 KiB 帧上限分配前拦截、单次随机挑战 + HMAC-SHA256 防重放（控制令牌落盘受限 ACL `<root>/control.token`，不进命令行/日志/HTTP 状态），提供 `status`、`drain`、`shutdown` 三动作；
  - **POSIX 假设全面收口（`locking.py`、`server.py`、`__main__.py`、`config.py`、`requestlog.py`、`host_leases.py`、`upgrade_verify.py`、`engines.py`、`device_contract.py`、`engine_presets.py`）**：Windows 路径全面杜绝 `os.kill(pid, 0)` / `fcntl` / `killpg` / Unix 托盘伴侣；`GatewayServer` 在 Windows 禁用 `SO_REUSEADDR` 并启用 `SO_EXCLUSIVEADDRUSE` 确保异根同口明确 `exit 3` 冲突，新增优雅排空（`draining`）与在途请求计数；
  - **CLI 手动生命周期与 `restart`（`packages/product/bin/win-ctl.cjs`、`atlasfabric.cjs`）**：开放 Windows `start`/`status`/`stop`/`restart`/`doctor`（显式声明 `tray=false`、`supervisor=false` 无崩溃自愈，WIN3/WIN4 补齐）；新增全平台 `atlasfabric restart`（先核验归属并优雅排空停净旧代，超时或归属不符立即保留原现场且绝不另起第二实例）；扩展 `scripts/acceptance/product-windows.ps1 -Stage WIN2` 覆盖 AC-32a–d 全量实机验收。

## [0.1.81] - 2027-01-02

- Phase 7 WIN1 Windows x64 离线运行时打包、安全归档审计、版本代原子解包与原生验收落地（FR-31 / T-31 / AC-31a–c）：
  - **三平台单包确定性构建（`scripts/build-product.mjs`）**：锁定 `python-build-standalone` `20261026` CPython `3.11.18` Windows x64 MSVC 精简版（SHA-256 `67215a7bf164…8f68b4`）并随同一 npm `.tgz` 打包（`vendor/atlasfabric-runtime-win32-x64/`），构建期执行安全归档审计与 2 字节 PE magic-byte（`4d5a`）白名单门禁修正；
  - **Windows 运行时代与归档安全层（`packages/product/bin/lib.cjs`、`config.py`）**：开放 `win32+x64` 映射（明确拒 `win32/arm64`）、默认数据根 `%LOCALAPPDATA%\AtlasFabric`（保留 `--root`/`ATLASFABRIC_HOME` 优先并检测遗留根并存歧义）、纯 Node ustar/PAX 归档预审计（防路径穿越、绝对路径/盘符、符号链接/硬链接重解析点、Windows 保留设备名与大小写冲突）、单写者并发锁与同卷不可变版本代（`runtime/versions/<version>-<digest>/` 含独立 `python/` + `gateway/` + `console/index.html` + `manifest.json` 与 `runtime/active.json` 原子切换）；
  - **CLI 与只读诊断（`packages/product/bin/atlasfabric.cjs`）**：新增 `atlasfabric runtime prepare` 与 `atlasfabric runtime verify`（`-I` 隔离校验 `python.exe`、`sqlite3`、`ssl`、`_vendor/httpx`、`atlasfabric_gateway`、模板与控制台完整性），`doctor` 保持严格零写盘并回报 `windows_capability=win1_runtime_only`；WIN1 阶段对 Windows `start`/`stop`/`status` 显式门禁提示（WIN2 开放安全进程与锁适配）；
  - **Windows 原生验收脚本（`scripts/acceptance/product-windows.ps1`）**：提供标准 `-Tarball`/`-ExpectedSha256`/`-Stage`/`-TempRoot` 入口，覆盖离线安装、空根只读 `doctor`、中文+空格路径、并发解包、剥离 prefix 非 CLI 资产后的独立自检。

## [0.1.80] - 2027-01-02

- 修复场景启停 / 原子切换在 RTX 5090 D 实机 P1 `managed_reclaim` 强指纹校验下的 `409 pending_reclaim` 缺陷：
  - **`scene_ops.py` 独立 `verified.json` 账本**：`last_verified_preset_id` 改落独立 `0600` `O_NOFOLLOW` 账本 `<root>/presets/verified.json` 并投影至 `GET /admin/engines/scenes/status`，**严禁在 `mgr.start()` 之后再回写 `engines.json`**，确保在跑容器声明指纹 `launch_txn.canonical_fingerprint(spec)` 终生不变，后续一键停止与跨模型热切换 100% 通过 P1 回收核验；
  - **`engine_presets.py` `switch_engine_preset` 顺序修正**：对已在跑（`owned`）引擎执行 `start=true` 切换时，先按旧 `cur_spec` 调 `mgr.stop` 完成 P1 指纹核验释租，再原子落盘新 `tuning.conf` 与 `engines.json` 并调 `mgr.start`；
  - **回归钉（`test_scene_lifecycle.py`、`test_engine_presets.py`）**：假引擎接入真实 `launch_txn.canonical_fingerprint` 强核验，确保启后零指纹漂移。

## [0.1.79] - 2027-01-02

- AtlasInfer 分模型全长上下文 Coding Agent 典配、自定义模式预设、场景一键启停/原子切换状态机与控制台 `#/local` 快捷控制栏全量落地（PR #270 + PR #271 / `REQ-AF-PRESET-01..12`）：
  - **内置分模型全长上下文典配与自定义模式预设（`atlasinfer_presets.json`、`engine_presets.py`）**：
    - 内置 8 档经 RTX 5090 D 32 GB / 61 GiB RAM 实测零 Swap 验证的全长上下文典配（Muse `256K×16 / 512K×6 ★ / 512K×8 / 1M×2` + Qwen4 `256K×12 / 512K×4 / 512K×6 ★ / 1M×2`，强制 `max-context >= 262144` 零短序列，每模型独立场景表）；
    - 新增用户自定义模式预设（`custom:<model_id>/<name>`，落盘 `<root>/presets/custom/` `0600` `O_NOFOLLOW`），与内置典配共享白名单/禁止键/能力互斥（`kv-page-budget`/`kv-resident`/`qsa-indexer-dtype`/`dflash2_max_concurrency`/`certified_kv_dtypes`）及三层内存（VRAM : 流式 RAM / 热 KV RAM : SSD）零 Swap 确定性规划，正被引用时删除返 `409 preset_in_use`；
    - 落实 `/cache` 与只读模型目录非嵌套检查及 `O_NOFOLLOW` + `fsync` + `os.replace` + `0600` 原子落盘 `<root>/presets/engines/<engine_id>.conf`（移除引擎时幂等清理）。
  - **容器防漂移标签与场景一键启停 / 原子切换状态机（`engines.py`、`scene_ops.py`）**：
    - 受管容器发射追加只读标签 `--label af.preset_id=...` 与 `--label af.preset_fingerprint=...`（SHA-256），支持只读 `inspect_preset_labels` 零猜测判别运行态与声明态漂移；
    - 新增 `SceneManager` 异步状态机（`preflight → draining_source → releasing_lease → applying_preset → starting_target → verifying_ready → committed`，失败自动 `rolling_back → rolled_back / rollback_failed`）、`<root>/scene-jobs/job-<16hex>.json`（`0600` 断线续查账本）、同 GPU 单飞互斥（`409 scene_transition_in_progress`）、15 分钟 `request_id` 幂等（`409 idempotency_conflict`）、`start` 同模式幂等（`200 already_running`）/ 他引擎占卡保护（`409 gpu_occupied_by_engine`）与 `stop` 优雅释租（`pending_reclaim` 409 显式拒吞、完整保留 `/cache` 与 `tuning.conf`）。
  - **原生管理端点与契约守卫（`engine_handlers.py`、`server.py`、`af-native-api-contract.md`、`test_af_native_contract.py`）**：
    - 开放 `/admin/engines/presets*`（`GET` 目录/详情、`GET/POST/DELETE` 自定义模式、`POST` `plan`/`import`/`switch`）与 `/admin/engines/scenes/*`（`GET` `status`/`jobs/<job_id>`、`POST` `start`/`stop`/`switch`，支持 `?wait=true&timeout_s=<N>`），全部登载至原生契约并纳入双向防漏守卫。
  - **CLI 双子命令族直通（`packages/product/bin/atlasfabric.cjs`、`__main__.py`）**：
    - 新增 `atlasfabric preset <list|show|plan|validate|render|import|switch|save|delete>` 与 `atlasfabric scene <list|status|start|stop|switch|job>`，支持 `--json`、默认 `--dry-run`（`import`）与离线 `scene job <id|--latest>` 查询。
  - **控制台 `#/local` 顶部场景快捷控制栏与典配导入（`api/af/enginePresets.ts`、`SceneSwitcherBar.tsx`、`LocalPresetPanels.tsx`、`LocalWorkbench.tsx`）**：
    - 保持 6 工作台 IA，在 `#/local` 顶部挂载 `SceneSwitcherBar`（宿主 GPU/VRAM/RAM 态势条、当前在线场景与 `[一键停止]`、分模型内置+自定义模式胶囊与保存/删除抽屉、含实时零 Swap 预算与自动回滚开关的切换确认面板、1.5s 轮询内联阶段进度条），同步在引擎详情页与典配分区提供切换与导入能力，配套 Vitest、网关单测与 8 矩阵 Playwright E2E（`e2e/local-presets.spec.ts`）。

## [0.1.78] - 2027-01-01

- Phase 6 N4 企业代理管理接口、CLI 脱敏诊断、S1 导出脱敏与控制台配置卡落地（T-30 / AC-30a–d，Phase 6 全面收口）：
  - **受保护管理 API 与原生契约登记（`network_handlers.py`、`server.py`、`af-native-api-contract.md`、`test_af_native_contract.py`）**：
    - 开放 `GET /admin/network`（返回脱敏已保存配置 + 运行实例生效快照与 CLI/环境覆盖提示 + 可用 CA 列表 + 已注册供应商，绝不回显凭据明文）、`PUT /admin/network`（强制 CAS `expected_revision` 409 冲突保护、`credential_action=keep|replace|clear` 显式意图、拒绝占位掩码、独立 `*` 绕行需 `confirm_wildcard_bypass=true`、受控 PEM `ca_upload` 与 `proxies/cred-*` 暂存原子提交与失败清理）；
    - 开放零网络副作用 `POST /admin/network/preview`（仅接受已注册 `provider_id` 拒自由 URL）与受限阶段测试 `POST /admin/network/test`（需已保存 `provider_id` + `expected_revision` + `confirmed=true` + 限流 + 零模型生成；明文正向代理标 `proxy_reachable_only` 且 `model_reachability="skipped"`）；
    - 同步登载 `/admin/network*` 至 `docs/architecture/af-native-api-contract.md` 并纳入 `test_af_native_contract.py` 防漏守卫。
  - **S1 导出脱敏（`config_diff.py`）**：`redacted_export` 新增安全脱敏 `network` 段（不含凭据明文或 `credential_ref` 原始内容）。
  - **CLI 与只读诊断（`packages/product/bin/lib.cjs`、`atlasfabric.cjs`）**：透传 `--proxy-mode` 至网关；`atlasfabric doctor` 新增只读 `network` 段，清晰区分 `current_shell_env`（脱敏、零凭据）、`saved_config` 与 `running_instance`（网关停服或不可达时实报 `state="unknown"`）。
  - **控制台企业代理管理卡（`api/network.ts`、`workbenches/settings/NetworkProxyCard.tsx`、`e2e/network-proxy.spec.ts`）**：挂载于设置工作台，区分已保存值与运行实例覆盖提示、支持 CAS 409 重载、凭据轮换不回显、零网络预览与确认门测试；新增 AC-30c 8 矩阵（4 视口 × 明暗双主题）真网关 Playwright E2E。

## [0.1.77] - 2027-01-01

- Phase 6 N3 供应商独立代理覆盖、全辅助远端出口迁移与精准故障归属落地（T-29 / AC-29a–e）：
  - **供应商独立覆盖与单请求固定配置代（`egress_policy.py`、`server.py`、`pools_http.py`）**：开放每个供应商独立 `proxy_mode` 覆盖（`inherit`/`direct`/`environment`/`manual`），单次池请求锁定同一网络配置代快照，按每个候选自身目标与供应商策略重算出口。
  - **结构化 trace 阶段归属与共享代理同请求作用域（`proxy.py`、`pools.py`）**：利用 `httpcore` 公开 `trace` 扩展记录真实 CONNECT 状态码与 `start_tls` 阶段（严禁靠脆弱异常字符串推测 407）：精确区分 `proxy_connect`、`proxy_auth`（407 绝不重试同凭据、绝不透传 `Proxy-Authenticate`、不污染模型冷却）、`proxy_denied`（target 作用域：仅拒 A 目标时同代理 B 仍可选）、`proxy_handshake`（缺状态码保守回退）、`target_tls`（target 作用域）、`upstream`（HTTPS 隧道建立后模型 429/503 正常进入 R2 策略）、`ambiguous`（明文正向代理 502/503/504 保留阶段证据、绝不重放、C1 计量标 `uncertain`）与 `stream_broken`；同请求共享代理 P 发生 proxy 级故障时自动跳过 P 上后续候选，在零模型发送前提下尝试独立出口 Q。
  - **全声明辅助入口迁移与本机回环防劫持（`cloud.py`、`cloud_handlers.py`、`oauth.py`、`quota.py`、`engines.py`）**：`cloud.probe`、`cloud/discover`、`oauth/*` 与 `QuotaStore` 全面迁至统一 `n3_guard_decision` + `proxy.request_with_egress`；池实发回环自调用（`/admin/pools/real-test`）与本地引擎 `sleep` 显式使用 `ProxyHandler({})` + 禁重定向，在恶意环境代理下命中代理 0 次。
  - **R3 摘要与 C1 计量对账（`pools.py`、`requestlog.py`）**：`pool_summary` 逐 attempt 增可选出口字段（`egress_route`/`egress_stage`/`egress_revision`/`egress_reason`/`egress_proxy_id` 脱敏哈希），`requestlog.py` 同步入白名单（旧历史行缺键自动兼容）；未达模型的代理失败（`admitted=False`）不计入 C1 尝试行数，歧义响应标 `unknown_reason="uncertain"`。

## [0.1.76] - 2027-01-01

- Phase 6 N2 HTTP/HTTPS CONNECT 代理传输工厂、进程级全局租约池与未迁辅助保护落地（T-28 / AC-28a–f）：
  - **传输工厂与认证/CA 隔离（`proxy.py`）**：`_UpstreamTransport` 按出口决策动态构造直连 `httpcore.ConnectionPool` 或代理 `httpcore.HTTPProxy`（保留 `_WatchBackend`、`retries=0`、零重定向、`Accept-Encoding: identity`、四段超时与流关闭语义）；HTTP 目标走正向代理、HTTPS 目标走 `CONNECT` 隧道并追加受控企业 CA（不污染直连信任根、保留主机名校验）；剥离客户端伪造的 `Proxy-Authorization`/`Proxy-Connection`/`Connection` 逐跳头，确保代理凭据仅由代理传输注入、模型密钥仅在隧道内送达上游。
  - **进程级全局预算与代际排空注册表（`EgressClientRegistry`）**：全代全出口共享进程级 `max_connections` 并发上限与空闲池上限，以非明文哈希摘要为池键；配置切代时旧代仅标记 `draining` 待在途长流自然结束再物理关闭，`server_close` 全量释放；代理失败严格保持原决策、零静默降级直连、不污染模型冷却。
  - **跨线程 keepalive 看门狗防误杀（AC-28f）**：`_WatchedStream` 复用 keepalive socket 跨线程时即时重绑 `(tid, lease_id, ts)` 并解绑旧属主，`forward()` 结束即清注册槽位，确保旧请求迟到定时器绝不误杀新流，同时新请求期限仍可准确中断复用连接。
  - **全局推理接线与 N2 最低辅助保护（AC-28e）**：`server.py` 与 `pools_http.py` 接入 `EgressClientRegistry` + `forward_with_egress` 启用全局 `direct`/`manual`/`environment` 代理；对尚归 N3 迁移的供应商独立覆盖及 `cloud_discover`/`cloud_probe`/`oauth`/`quota` 远端辅助入口在代理生效时显式拒绝（零直连、不入模型冷却）。

## [0.1.75] - 2027-01-01

- Phase 6 N1 企业代理配置单写者、纯出口决策引擎与未支持策略外发保护落地（T-27 / AC-27a–i）：
  - **网络配置单写者（`network_config.py`）**：定义 `<root>/network.json` schema v1 严格校验与 CAS 原子写原语；缺文件默认 `direct`（revision 0）；损坏、未知字段、版本越界、非法 URI（首版仅允许无 userinfo/query/fragment 的 `http://host:port`）、非法 CIDR / 混合通配符、`ca_bundle` 穿越或非 PEM、多端点共享单一 `credential_ref` 均 fail-closed 拒绝，绝不静默降级直连。
  - **纯出口决策引擎（`egress_policy.py`）**：启动期捕获不可变环境快照（区分空白/未设、检测大小写变量冲突，零网络/零 DNS/零读取系统代理注册表）；严格按五步决策序求值（回环/管理/本地引擎强制直连 → `CLI > ATLASFABRIC_PROXY_MODE > 文件 > default` 与供应商覆盖 → `environment`/`manual` 端点解析 → 零 DNS `NO_PROXY` 域名/CIDR/端口/独立 `*` 匹配）。
  - **N1 未支持策略外发保护（AC-27i）**：`__main__.py` 接入 `--proxy-mode`，`server.py` 与 `pools_http.py` 外部外发前过 `n1_guard_decision`——显式非默认代理策略或损坏配置阻止外发（返回 `503 policy_not_supported` / `config_invalid`，零直连零代理，池路不计模型冷却），本机回环与管理修复面保持可用；缺配置旧安装默认直连行为零变化。

## [0.1.74] - 2027-01-01

- 本地推理首期 P4 只读 9 字段 RSI 诊断、原生契约双向守护与 Hint 第 4 步定型落地（L04 / K12）：
  - **独立只读 RSI 诊断模块（`rsi_diagnostics.py`）与原生端点 `GET /admin/diagnostics/rsi/<id>`**：严格 9 字段白名单（`deployment_id`、`runtime_generation`、`observed_at`、`collection_state`、`reason_code`、`engine_version`、`runtime_state`、`served_model`、`queue_depth`）；按 `atlasinfer:0.2.26-sm120a` 实机样本映射 `build_version`/`state`/`model_id`/`queued_requests`，彻底剥离原始配置、路径、凭据与内部调试字段；仅回环 GET、拒重定向、≤2s 超时、≤256 KiB 体积上限、`Cache-Control: no-store`，诊断采集与降级均**零写入**配置域与路由健康账本。
  - **原生契约双向守护（K12）**：同步登载 `/admin/diagnostics/rsi/<id>` 及 9 字段白名单于 `docs/architecture/af-native-api-contract.md`，`test_af_native_contract.py` 增加 RSI 9 字段双向断言；AST 边界测试确保 `rsi_diagnostics.py` 独立于 HTTP/路由层。
  - **控制台条件渲染（L04）**：`LocalWorkbench` 仅在选中 `managed_adapter === "atlasinfer"` 实例时挂载只读 RSI 面板，Mac 纯本地金属实例及通用引擎完全隐藏且零请求。
  - **Hint 架构第 4 步保留裁决**：`docs/sdd/architecture-hints/progress.md` 正式签收 `keep`，四步计划闭环收束。

## [0.1.73] - 2026-12-31

- 本地推理首期 P3 三入口统一受管资格、任务防串与零出站保障落地（K07–K09、K11）：
  - **三入口统一受管资格真值（`engines.managed_eligibility`）**：直连裸名、`local/<alias>` 显式寻址与逻辑模型池（dry-run、`/admin/pools/status`、`/admin/routing/explain` 与真实转发）共享同一受管就绪判据（租约与代际准入、非睡眠/切换/排空、同代同实例 `model_evidence=="matched"` 及任务分类校验）。
  - **受管本地零出站保证**：受管引擎声明的裸别名在停机、未就绪、模型证据失配或换代过期时，直路由一律锁定回落受管本地引擎并返回 `503 local_not_ready` / `engine_unavailable`，绝不静默漂移至同名远程上游或云端；`local-only` 池严格零出站，跨位置池保持显式策略回退；存量非受管引擎行为完全不变。
  - **任务分类防串（K09）**：会话面（`/v1/chat/completions`、`/v1/messages`、`/v1/responses`）与模型池选择器全路径拦截 `embedding` / `rerank` 等非 `llm` 引擎（直连 `400 task_mismatch`，池 dry-run 显式标 `task_mismatch`、实发 `503` 零转发）。
  - **别名碰撞登记门禁（K11）**：`PUT /admin/engines` 与 `POST /admin/packs/install` 对受管本地别名校验与现有池名、启用远程上游及启用云模型裸名碰撞，冲突即返 `409 alias_conflict` 且零写盘。

## [0.1.72] - 2026-12-31

- 本地推理首期 P2 双端真实受管引擎与模型级就绪落地：
  - **共用就绪与资产完整性（`readiness.py`）**：新增 `/v1/models` 有界无重定向探针与 `matched/mismatch/unverifiable` 三态模型级证据投影（受管引擎作为硬就绪门禁；旧引擎与工作台只读展示不改存量路由判据），以及非符号链接+SHA256 资产核验（K05）。
  - **Mac Darwin 统一内存受管与 Metal 正式条目（R4c-c / M01–M03）**：新增 `llm.llama-cpp-metal` 正式目录条目与预置资产安装校验；`device.domain="darwin-unified-memory"` 支持 M02 发射预算闸（防重复扣预留、高压与未知拒启）、`-lv 4` Metal 层卸载日志核验（拒 CPU-only）及 `footprint -p <PID>` + `ps pgid` + `holder` + `port` 独立释放核验（已在 Apple M3 Pro 真机实证全过）。
  - **Linux AtlasInfer 加固受管适配器（L01–L02）**：新增 `llm.atlasinfer` 正式条目，容器发射采用非 root `--user uid:gid`、`--read-only --tmpfs /tmp --cap-drop=ALL`、回环双口（`127.0.0.1:<data>:8080` + `127.0.0.1:<admin>:8081`）与只读 `0600` `--config /run/af-secrets/serve.conf` 随机管理令牌（零 `-e`/`--admin-token` 明文泄露，停机后原子清理），管理口降级与数据面隔离；新增显式可选的工作站桌面 GUI 占卡白名单策略（缺省仍 fail-closed）（已在 RTX 5090 D + Docker 29.1.3 + `atlasinfer:0.2.26-sm120a` 真机实证全过）。

## [0.1.71] - 2026-12-31

- 修复 Linux 实机受管 GPU 两项 P0 缺陷：`nvidia-smi` 计算占用探针字段由 `pid,uuid` 修正为 `pid,gpu_uuid`；真实 Docker 停机后 `NetworkSettings.Ports` 为空时，退场核验（`require_running=False` 且容器已停）回查 `HostConfig.PortBindings` 严格核验端口绑定，解除合法受管容器停止/中断恢复时的 `409 pending_reclaim` 阻塞（已在 RTX 5090 D + Docker 29.1.3 完成 L03 五场景全过验证）。
- 本地引擎声明新增可选 `openai_native: bool`，当 `anthropic_native=true` 且 `openai_native=true` 时，直连与路由池对 `/v1/chat/completions` 与 `/v1/messages` 均原生直通不做反向桥接；补齐无密钥零伪造鉴权头及禁止透传伪造 `X-Atlas-*` 管理头的双路回归测试。

## [0.1.70] - 2026-12-31

- 本地推理首期加强 Linux 宿主资源归属与受管生命周期核验；已完成双端同 tar 层 SHA256 对拍与正式发布。Mac 统一内存受管专项移至后续版本，既有路径保留。

## [0.1.69] - 2026-12-27

- 路由池模拟预览对"本地未就绪"被排除的候选给出可选说明（hint）：显示影响、可展开依据（预览时点/理由/池修订），并提供"查看本地推理"跳转。畸形或超限数据自动降级为原有理由显示；预览零副作用语义不变。PR 主线门禁新增同规则的证据报告（建议性）。

## [0.1.68] - 2026-12-26

- 路由池组沿用云端接入的目录与详情布局。选择池后只展示该池的候选与操作，批量勾选独立于详情选择。

## [0.1.67] - 2026-12-26
- 六工作台统一界面层级。导航采用 AtlasFabric 标识与 @AtlasWork 署名。总览可从异常定位路由池，路由池新增目录与候选健康筛选。本地、云端与设置按操作任务分区。

- 重做用量观测。首屏汇总请求结果、Token 消耗和首字延迟。用量明细、请求排查、成本与余量分区，支持从失败数下钻最近记录。窄屏使用带标签的记录布局，云端余量按来源和字段展示。

## [0.1.66] - 2026-12-26

### 新增
- **导入应用与恢复端点（`POST /admin/config/import/apply|restore` + `GET /admin/config/import/status`，#242）**：
  S3 收束——预览消费式应用（锁内幂等回执/维护与快照活域双向门禁/写后核对漂移
  `written_unverified` 任务态非零写）、固定恢复点 `<id>.before.json`（0600）与
  恢复零写拒绝（应用后编辑 409 `edited_since_apply`）、断线 status 只读核验
  三分支（applied/failed_no_write/pending_reconcile，GET 无写盘副作用）、损坏
  任务记录 fail-safe（`job_corrupt` 409 不绕幂等闸）。控制台导入向导提交激活：
  request_id 发前落 localStorage、未知结局 status 核验找回（回执真实计数）、
  写成功后过期 selections 不重放（假警报根治）。

## [0.1.65] - 2026-12-26

- 产品包 0.1.65（S2 差异预览 FR-25/AC-25/AC-25a，#239；SDD 2026-12-20-upgrade-and-routing 阶段五第二项）。**导入预览端点**：受保护零写 `POST /admin/config/import/preview`（af-native 契约登载）——服务端原始校验先行（重复对象键 `object_pairs_hook` 拒/`fabric-` 保留前缀拒/bool 冒充 type 级拒/413 按解析后 file_raw UTF-8 字节/409 仅 corrupted+external_unversioned，unknown=正常态）；五组静态归属（added/identical/conflict/blocked/local_only，仅比 id/kind/models）+行级可行性与 pools 启用候选 `model` 引用悬空阻断；本地补全（source=user/enabled=false/双 ingress=false/无凭据）后过 `_validate_profiles`+合并图命名空间互斥；**内存预览标识**（15min TTL 惰性清理/容量 256/绑定完整四域基线+完整变更集，S3 apply 仅凭标识取用）；基线漂移返 200 新代；**AC-25a 幂等**：rename_to 本机已存在同内容→`skipped_identical` 不入变更集。**导入向导**（Settings 高级区）：客户端预检复用 S1 校验器不触网、递增 seq 序号闸（迟到响应丢弃）、对账四元组确认行（file_meta SHA256 与标识绑定同源+J6 勾认）、失效三语义（换文件/revision 漂移/过期）、离开守卫 dirtyForm 注册；空 rename_to 不派发预览（全量并行闪败根治）。e2e 五链 40 例（零写=除 preview 自身 POST 外非 GET=0）；两端评审（整体层方案 v1.2 六钉+实现票 R1-R4 修复轮+放行；Mac 交接面 J4-J7+终头票，均同意合入）。

## [0.1.64] - 2026-12-26

- 产品包 0.1.64（S1 profile 导出 T-24/FR-24/AC-24，#236；SDD 2026-12-20-upgrade-and-routing 阶段五首项）。Settings 高级区新增「导出模型 profiles」卡：导出文件形 `atlasfabric_profile_export` v1（五顶层键 atlasfabric_profile_export/schema_version/source_version/exported_at/profiles+条目码元排序；排除键 credential_ref/ingress/enabled/source/note/default_route 及地址形键不入导出、固定文案不回显值）；单读 GET /admin/profiles 快照同源（导出零二次 fetch，e2e 页级零写取证）；TextEncoder UTF-8 字节限 1 MiB/500 条目（超限 alert 不派发下载；对象 URL 用后延时回收）；导入校验器严格拒分向（组装器跳过 vs 校验器拒：五顶层键白名单/ID 规则+重复 ID 大小写折叠/条目级白名单/models 非空+同条目重复拒+fabric- 保留前缀拒/空集拒/旧名互斥；同名模型同条目 models 数组合法）。e2e 真下载链（download 事件落盘字节过自家校验器+排除标记不泄）+pools 写链移专属写池 fabric-edit（fabric-web 全程只读，F03a 原严格序断言复原）。D7 跨机配置可移植裁决落台账（手动文件交换+部署事实单向 Mac→Linux+收窄边界三条款）。gateway 零改动（导出走既有只读端点）；console vitest 496+tsc/lint 净、e2e 248/248（冷空 root 两轮复跑）；两端评审（整体层方案 v1.1 六钉+实现票 M1-M4+终核通过；Mac 交接面终审+终头票+新 head 双快核放行，均同意合入）。

## [0.1.63] - 2026-12-25

- 产品包 0.1.63（W3 配置与操作 FR-23/AC-23/T-23，#233；SDD 2026-12-20-upgrade-and-routing 阶段四收束件）。**五态独立反馈**：useSaveGuard 共享件（模块级注册表同步锁——双击恰一次写+九键锁表覆盖 engine/cloud×4/probe 互斥/settings-config 三写口/upgrade；待核验四分类读回=已应用/未变化/其他更改/无法确认，触发=reject/5xx/显式超时；断线恢复禁止自动重放）+ Local 生效徽章（ownership/spec_match 口径+重新查询）/Cloud 凭据仅设置态+409 清 apiKey（改现行保留行为）/Settings upgrade D1 三校验（重拉 plan 比 plan_id+sha256+expires_at 过期作废）。**脏表单三径守卫**：Shell displayedRoute 与地址解耦（全量派生防高亮/正文分裂）+nav 与站内深链预拦截（零地址取消）+Back/Forward 按 navIdx 差 history.go 撤销+dirty-only beforeunload；HashRouter 两处 replaceState 保 history.state（afEntry 不再被筛选擦除）。**冲突处置**：409 保留非敏感草稿+清秘密输入+三动作（重锚/弃稿/展差异）均不自动重发。gateway 零改动（D2）；console vitest 476+tsc/lint 净、e2e 240/240×8 矩阵（含断线三段写计数/冲突链/守卫三径）；两端评审（整体层方案 v1.1 八钉+实现票两轮+终核通过；Mac 交接面 v1.1+终头票，均同意合入）。

## [0.1.62] - 2026-12-25

- 产品包 0.1.62（W2 观测与诊断续件+收口补件，#230；SDD 2026-12-20-upgrade-and-routing 阶段四）。**续件五项**：O1 迟到覆盖不变量行为钉（慢 day 响应迟到 resolve→视图仍 24h，keyed query 行为级取证）+ 回返焦点兜底（原行消失聚焦列表标题锚，去 aria-hidden 读屏可宣告）+ SourceBadge 消费落位（at 取响应体时间戳：pool=observed_at/usage=to_ts/costs=as_of/requests=attempt ts）+ refetch 保形（滚动位置与展开队列跨轮询保留；规格勘误：池队列折叠态=持久偏好带重载记忆）+ pools/zones e2e。**收口补件（两席票文 pins）**：StatusWorkbench 下钻入口本体（健康卡裸链收编 `#/pools?health=cooling`；异常事件卡 category model/routing→`#/usage?outcome=failed`，其余域显式「无下钻」不产死链，id 不入 URL）+ AC-22 全路径 e2e（异常卡点击→URL 带筛选键→列表只显示筛后行→清除筛选 replaceState 移除键+history.length 不增长→未知 outcome 白名单清理不白屏）。**Mac 终审三互补 Minor 清账**（O1 resolveDay 守门前移防场景空转/焦点锚去 aria-hidden/refetch e2e waitForResponse 取代定长等待）；refetch 保形 e2e flake 根治（body minHeight 注桩解耦天然高度+overflow-anchor:none 关浏览器代偿）。gateway 零改动（D2）；console vitest 450+tsc/lint 净、e2e 192/192×8 矩阵稳定；两端评审（整体层续件复核票+补件票+终头增量确认；Mac 交接面终审票+三 Minor+终头票，均同意合入）。**W2 收束随本版发布回执落账。**

## [0.1.61] - 2026-12-25

- 产品包 0.1.61（W2 观测与诊断 T-22 首件，#227；SDD 2026-12-20-upgrade-and-routing 阶段四）：UsageWorkbench outcome 筛选实际尝试区（face 白名单 outcome=all|failed，:41 首批示例值域，gateway 零改动）+ entryState 按历史项内存态（goBack 保选中行/reload 只恢复白名单筛选——AC-22 与 :42 各自钉住）+ useFaceQuery 重复键差一钉（重复键回默认并清理地址）+ SourceBadge 数据来源三源徽章（live=实时快照/estimate 必带「按当前价目」/history=attempt ts）+ DryRunPreview 零增量证据钉（连续预览零推理路径）+「清除筛选（本页）」钮。**移除注记（O2，版本史留痕）**：0.1.60 曾列交付面的 sequenceGate 序号闸于本版**清退**（W2-3 无消费方死代码；迟到写隔离由 keyed query 结构天然承担，W1-M1 终态=清退非消费入台账）。gateway 零改动（D2）。两端评审（整体层简报同意开工+首件通过；Mac 交接面前审同意开工+终审同意合入，O1–O3+续件清单五项入台账）。

## [0.1.60] - 2026-12-25

- 产品包 0.1.60（W1 shell T-21，#223/#224；SDD 2026-12-20-upgrade-and-routing 阶段四，D6=保留六工作台+深链用户裁决）：HashRouter 参数化（path/params 拆分，带参深链直达/刷新/前进后退保参）+ useHashQuery/useFaceQuery 独立筛选读写（face 白名单+非法值清理地址+replaceState 不刷后退栈）+ URL 筛选首批（usage window/cost_window 双维分名、pools health=all|available|cooling）+ AsyncSection 公共数据视图六态（staleness 唯一源=块2 config_version 令牌）+ sequenceGate 序号闸 + theme.css 语义刻度（间距/排版/状态色/聚焦环）+ Drawer 焦点恢复修复（条件卸载 cleanup 汇）+ AC-21 参数化深链走查 8 project 80/80。gateway 零改动（D2 纯控制台面）。两端评审（整体层同意开工+收口通过；Mac 交接面同意实施+两件终审通过，钉全收）；console vitest 440、tsc/lint 净。

## [0.1.59] - 2026-12-23

- 产品包 0.1.59（C3 预算 T-20，#218；SDD 2026-12-20-upgrade-and-routing 阶段三）：`config/budgets.json` 金额阈值域（(provider,currency,window) 独立 CAS，threshold 字符串形 Decimal，display_enabled 仅展示开关，提示不参与选路——D5 裁决）+ GET/PUT /admin/costs/budgets（400/409 语义）+ GET /api/metrics/costs（读时直和聚合：四态 reached/incomplete/unset/ok、分原因计数两级口径（组级币种视图/顶层尝试级唯一分类）、供应方级证据缺口传播、legacy 旧行不归属、coverage_incomplete 日志覆盖语义；窗口 {24h,7d,30d} 独立枚举未知值 400、as_of 显式共用截止时点；受限态=providers 面先例骨架）+ UsageWorkbench 成本核对卡（独立滚动窗三段，编辑面仍 CLI/API）。零 schema 变更。两端评审（整体层通过 2 Minor 收口；Mac 交接面同意合入 Important T20-X2 路线 a 收口）；gateway +27 测试全量 1908、console vitest +4 全量 414。

## [0.1.58] - 2026-12-23

- 产品包 0.1.58（C2 价目 T-19，#215；SDD 2026-12-20-upgrade-and-routing 阶段三）：`config/prices.json` 版本化价目（CAS 全量替换；区间键=provider/model/币种×起点左闭右开——显式穿插重叠拒绝、相邻与开放末端接续允许、已写入区间（键+起点）值不可变=修正以新增更正区间表达，D5 裁决）+ `pricing.value_event` 读时估值（三价公式写价≠读价 /1e6；缺价只阻断非零分量、非零缺价=整笔空+指名列；usage_unknown 直通 C1 原因；已知零估 0；Decimal 字符串形全程）+ GET/PUT /admin/prices（PUT=_guard_local CAS）+ /api/requests/<id> 明细态 cost.attempts[]（逐计量行×价目在册币种，按币种独立核对）。零 schema 变更（D2：价目在配置面不入库）。两端评审（整体层同意无 Important、Mac 交接面同意合入三钉全落实）；gateway +21 测试。

## [0.1.57] - 2026-12-23

- 产品包 0.1.57（C1 计量 T-18，#212；SDD 2026-12-20-upgrade-and-routing 阶段三）：`request_attempts` 计量明细表（schema v8——每次真实发送一条，UNIQUE(request_id, ordinal) 幂等去重；跳过不计费、失败尝试保留上游用量、流中断/缺证据=unknown 区分已知零、摘要截断标注覆盖不全）+ 缓存分列不压扁（Anthropic cache_creation 写价与 cache_read 读价分列，obs.parse_usage_detail/scanner result_detail，tokens_in 恒总输入）+ 直连行 token 证据在场才投影 ordinal=1 + 计量写入主记录后独立 try+失败计数器（fail-visible）+ forget 行明细同事务清理。两端评审（整体层有保留同意 8 项全采纳；Mac 交接面同意实施两钉全吸收）；R3 双端验收 31/31 PASS；D5=版本化价目+预算提示（#211）。

## [0.1.56] - 2026-12-23

- 产品包 0.1.56（R3 路由解释与协议兼容 T-15/16/17，#208；SDD 2026-12-20-upgrade-and-routing）：pool_summary v1 附加键（候选顺序选择代快照 attempted/blocked/skipped、逐跳 wait_ms 与切换原因固定码、retry_wait_ms/total_elapsed_ms、truncated/attempts_total 上限 64）+ 请求关联号（行 id 入列并回戳摘要 request_id）+ GET /api/requests/<id> 单行详情（受限态行骨架降级，两态 no-store）+ dry-run 预览标注 previewed_at/config_revision + 控制台轨迹展开与 dry-run 预览面（旧记录「历史未记录」兼容、当前代次对照）；协议×鉴权×流式 18 格矩阵复现 Issue #21（Q03 契约①实现完整，修复范围=0）；配置面字符串写/读双层长度钳制（120）。gateway +43 测试、vitest 410、e2e 144、product-e2e PASS。

## [0.1.55] - 2026-12-23

- 产品包 0.1.55（R2 故障恢复与并发验证 T-12/13/14，#205；SDD 2026-12-20-upgrade-and-routing）：并发演练 10 例特征钉（同键越点恰一胜者/双键部分占用释放/迟到成功不清新冷却/恢复后重叠准入/空闲零探测——零生产语义改动）+ 故障矩阵与流式提交边界审计确认既有 30+ 特征钉覆盖全表 + health.summary.earliest_recovery_ms（全排除时可知最早机会，不虚构恢复时间）。

## [0.1.54] - 2026-12-22

- 产品包 0.1.54（R1 统一健康证据 T-10/T-11，#202；SDD 2026-12-20-upgrade-and-routing）：CooldownStore 证据记账（零新写口）+ evidence_snapshot 只读快照（半开过期条目如实保留）+ pool_health 统一投影（状态优先级表/scope 隔离域/多重冷却全解除/试探中/OAuth 账号域证据附注）+ GET /admin/pools/status 附加 health（同锁同代同观察时点，旧客户端兼容）+ 控制台池行健康条与 StatusWorkbench 异常入口。health 单测 15+HTTP 5；池族回归 116；e2e 128。

## [0.1.53] - 2026-12-22

- 产品包 0.1.53（U3 客户端复核 D3 · T-09，#199；SDD 2026-12-20-upgrade-and-routing）：网关单次授权账本（real 授权即消费位 O_EXCL 先落盘后请求、结果未知禁止自动补发、outcome 一经写入不可覆盖）+ CLI upgrade verify（默认合成三检零外部调用；--real 经 HMAC 实例挑战后对本实例发无工具 max_tokens=1 短请求；429/超时单列待复核）+ 控制台 VerifyPanel（成功态合成验证自动运行、real 显式勾选、待复核隐藏授权入口）+ 安全复审三轮收口（身份双源核验/HMAC 挑战、密钥 env·stdin 通道、边界脱敏、TOCTOU 串行化 flock、rename 原子接管、生命周期门）。bin 95/95；gateway 1784+111 subtests；e2e 128。

## [0.1.52] - 2026-12-22

- 产品包 0.1.52（U3 断线续查 T-08，#196；SDD 2026-12-20-upgrade-and-routing）：CLI upgrade plan|apply|status（D1 确认串重放+live 漂移即拒+--handoff 交接）+网关 GET jobs(/id) 白名单快照与 POST plan|jobs 提交面（材料服务端派生、幂等复用/冲突 409）+控制台确认/结果/断线三视图（断线仅退避重读绝不重发、旧版降级 CLI 指引）+监督循环 runOnce 接线+安全复审五项收口（备份有界化/请求库三态/量测 fail-closed/注册表互斥/实例双源核验）。bin 88/88；gateway 1774+111 subtests；e2e 128。

## [0.1.51] - 2026-12-22

- 产品包 0.1.51（U2 升级执行器，#190；SDD 2026-12-20-upgrade-and-routing）：任务持久化+双锁+幂等+确认绑定（D1）+状态机全序迁移（committed 不可逆）+drive 监督内核（断点续办零重放）+切换/备份 handler+systemd 薄壳+救援命令+D2 准入 precheck 五例。bin 58/58；全量门禁随链。

## [0.1.50] - 2026-12-21

- 控制台和 CLI 提供只读版本检查，区分安装包、进程、运行时与页面版本。官方发布检查支持缓存和离线状态，升级前置条件未满足时列出阻断原因。

## [0.1.49] - 2026-12-18

- 产品包 0.1.49（#/cloud UI 精修，#181）：模型目录改 `.af-model-list/.af-model-row` 精密行列表（左右两区 grid 对齐，零换行错位）；VL 三态 SVG 眼形胶囊+语义文字（VL 已支持/纯文本/VL 未标，token+color-mix 双主题协调）；状态过滤条（已启用 N/共 M+三态筛选，纯视图态同源计数）；设置别名幽灵按钮；ProviderDetail 包 .af-card+顶栏左开关右操作+四字段 .af-form-grid2 2 列栅格；全站 .af-input 34px/8px+focus accent 光晕+120ms 过渡。既有 data-testid 全保留、业务语义零变更。

## [0.1.48] - 2026-12-18

- 产品包 0.1.48（收口 patch，#177 先行合入）：**/admin/diagnostics 损坏域 200 降级**——pools/cloud/profiles/engines 四配置读域级 try/except 降级（损坏域 None → 既有 isinstance 检查如实标 false+修复建议），被诊断对象损坏不再落外层 500（外层 except 保留给真自身故障）；「诊断面永不 500」对齐 config-domain-effect-matrix.md；解析失败项补 next_step（Q07 契约既有缺口）；product-quality 台账 Q05–Q14 对齐 dual-line-schedule。

## [0.1.47] - 2026-12-18

- 产品包 0.1.47（Q12+Q14 架构与文档收口，三版串行第三棒；**路由内核与前端业务零行为变更**）：**Q12 T1 server.py 三步拆分（parity-only）**——Handler 类方法按域迁出 config_handlers.py/security_handlers.py/engine_handlers.py（ServerDeps 前缀注入同既有 cloud_handlers/pools_http；新模块禁反向 import server，config_diff 既有反向引用一并解除），server.py 4030→2521 行，每步全量 pytest 1729 passed 等值；**Q14 T3 文档与限制终审**——README 六区行对齐现行控制台、known-limitations 九条终审计 sweep（九条全数有主：1→0.1.43、2→0.1.40、3→0.1.44、4→核销、5/6→0.1.46、7→0.1.40、8→0.1.42 重审保留、9→本版 denylist 验证钉收口）；**A07 双根隔离演练测试 3 例 + A11 Vitest 5.1.2**（jest-dom matchers 显式 extend+双参 d.ts；npm audit 0 漏洞）+ baseline A06/A07/A11/A12 核销；**干净环境首通+卸载演练抓出两缺陷随版修复**——① doctor config_integrity 聚合对齐 config-domain-effect-matrix.md 外部直改节（unknown/external_versioned 不再误告警「外部直改域」，干净首启曾顶层 ok:false；告警集合对齐控制台 IntegrityCard）、② ATLASFABRIC_HOME 经 lib.cjs resolveRoot 单写口兑现（--root > ATLASFABRIC_HOME > ~/.atlasfabric，与网关 config.py 同优先级；start/status/stop/doctor 此前静默忽略）；**遗留注记**——cloud 域损坏时 /admin/diagnostics 500（server.py 本版红线面待裁决）；时延感知按预设裁决不引入（维持确定性路由内核，本条即记录）；**随包 CHANGELOG 补录**——0.1.44/45/46 三条随包账缺失行（根账原有，随包账 0.1.47 补齐并标注）。

## [0.1.46] - 2026-12-17

- 产品包 0.1.46（Q11 性能基线+托盘收口，三版串行第二棒；**零路由/前端改动**）：**perf-baseline.py（stdlib-only 七节实测）**——包体大小（对照 0.1.40 基线）、首屏 API 装载序列（9/9 对照基线 9）、60s 轮询开销（p50≈1.5ms）、SSE 经网关 vs 直连 TTFB 差（p50≈2ms，最小桩真实流形）、SQLite 0/1k/10k 三点+长列表（api100@10k≈10ms——路由长列表无需虚拟化的实测依据，A09 收口）、RSS/FD/5xx soak 采样门禁；**1h soak 发版门禁 PASS**（8h/24h 异步命令落报告）；**托盘 #6 收口（含真实缺陷修复）**——真回环慢对端钉（慢头/慢体墙钟 ≤2×timeout×1.5）+实证滴流形可越过 2×timeout 上界（read(n) 跨 chunk 累积阻塞）→ read1 逐可用块+读前 deadline 判，总预算真实钳住；**托盘 #5 收口**——read_bearer_key 真函数三态钉（S4b-1 语义不变，状态读面已不调用）；known-limitations #5/#6 关闭行+baseline A09 关闭。

## [0.1.45] - 2026-12-17

- 产品包 0.1.45（Q10 六工作台打磨+空池删除，三版串行 0.1.45→46→47 第一棒）：**空池删除**——编辑态「删除路由池」（候选未清空禁用+提示「请先清空候选模型后再删除」；清空后二次确认经既有 PUT /admin/pools CAS 写口移除；409 冲突保留抽屉如实提示）；**剪贴板兜底（F07 收口）**——lib/clipboard.ts 统一口（clipboard→execCommand 回退→手动框三形 verdict），修复 navigator.clipboard 缺失时 await undefined 假报「已复制」，失败展开只读全选文本框引导手动复制，全站复制点单口；**Drawer 键盘闭环（F11 收口）**——ui-kit Drawer 单点四契约（初始焦点/Tab/Shift+Tab 面板内循环/Esc 关闭/关闭焦点恢复触发钮），全站调用方零改动；**六区矩阵**——e2e 新增 zones.spec（六区渲染+390×844 防溢出+导航闭环+500 异常态+受限态+剪贴板受限不假报，10 用例×8 project）。

## [0.1.44] - 2026-12-17

- 产品包 0.1.44（Q09 配置生效闭环+契约源+floor 收口，#172；工作单 39cc + 实施中增补 T0）：**T0 三高优回归修复（增补工单）**——CloudWorkbench 模型卡 label 误触（点「别名✎」触发 checkbox 致 user-added 模型被取消勾选消失；外层改 div、label 只包勾选+名）、「刷新远端目录」误接 invalidateQueries（改接真实 POST /admin/cloud/discover + candidates 未勾选候选渲染为可勾选卡）、VL（supports_vision）三态打标回补（tag 写口，与 disabled_models 兼容）；**T2a 配置备份与恢复**——`GET /admin/config/export`（脱敏导出：profiles 明文可携/bindings 形状/keys+secrets 指纹，零明文门禁钉）、`POST /admin/config/diff`（纯函数差异预览）、提交成功快照钩子（`backups/last-good/` 滚动 5 份，非 secrets）、`GET /admin/config/snapshots` + `POST /admin/config/restore`（CAS 预检 409 逐域如实+integrity 基线重建；恢复名严格语法整匹配——auto review HIGH 穿越修复）；**T3 AF 原生域契约源（A02 收口）**——docs/architecture/af-native-api-contract.md 单一事实源（21 端点逐行：方法/门/语义/实现锚点）+test_af_native_contract.py 防漏登钉（源码分派字面提取⇄文档登载双向+方法列同钉）；**T4 floor 可停用（known-limitations #3 收口）**——floor_models=(enabled∪specs)−disabled_models（缺省/空=存量零行为差）、provider-models disable/enable/remove/add 写口（声明保留/僵尸清理）、serialize 投影、CloudWorkbench 声明面解锁勾选（保留「声明面」徽章）；**T1 六态+草稿守卫**——ConfigStateBadge 六态（未保存/冲突/待生效/已生效/失败/已回滚）+DOMAIN_EFFECT matrix 锚定映射、useConfigDraftGuard 双标签页草稿保护（冲突三动作：对比差异/保留草稿重刷基线/放弃草稿加载最新——绝不静默覆盖钉）、SettingsWorkbench「配置备份与恢复」卡（导出下载/差异上传比/快照恢复二次确认）；**台账**——dual-line schedule 0.1.43 已发标注+0.1.44 本块、known-limitations #3 收口行、baseline A02 关闭。

## [0.1.43] - 2026-12-17

- 产品包 0.1.43（Q08 指标可信度与观测增强，#171；含 v0.1.42-1 修复）：**真实全局分位（F05-a 收口）**——/api/metrics totals 增 p50_ms/p95_ms/ttft_p50_ms/ttft_samples（窗口全部原始样本直算，无身份标签不受凭据门隐藏；by_model 加权平均统计错误废止，黄金数学样本钉 90×100+10×1000→p50=100）；**逐日趋势序列（#1 收口）**——新只读端点 GET /api/metrics/daily?days=N（1..30 非法回退 7；本地时区自然日桶+空日补 0；no-store）；**控制台四态**——请求失败/权限不足/空数据（绝不误报需钥匙）/正常有数，TTFT 直消费 totals，双趋势分离（近 7 日逐日+多窗口累计对比）；**归属核对呈现（A09）**——请求表物理模型（落点）/direction（v7 列）列+轨迹展开 direction+余额依据显式标注（无单价不折算实付金额）；**v0.1.42-1**——诊断 holder_alive /proc Linux-only（darwin 假陈旧锁）复用 engines.py pid_alive 跨端修复+接线钉；**《指标字典》**——docs/architecture/metrics-dictionary.md 五端点口径单源。

## [0.1.42] - 2026-12-17

- 产品包 0.1.42（Q05–Q07 首次接入/访问保护/自助诊断，#170）：**Q05 首次接入**——cmdStart JSON 增 `tray` 状态键（additive；缺省随启托盘/--no-tray 退出）+usage 提示；StatusWorkbench 首次接入引导卡（空目录且空池三入口+跳过记忆）；PoolsWorkbench F08 收口（空池+有模型=「从已配置模型快速创建首池」预填编辑器，无模型=三入口）；#/settings?import=1 导入深链。**Q06 访问保护（F06 收口）**——鉴权卡单一三态（本机免密调用中/已启用 API 密钥保护（N 把有效密钥）/密钥保护已开启·暂无有效密钥），矛盾并列（未初始化+已拦截）消除；按钮文案改口（语义零变更同写口）；生命周期钉（一次性回显/一键填入/刷新即清/localStorage 零明文/最后一把强提示）；known-limitations #8 重审维持保留。**Q07 自助诊断**——新只读端点 `GET /admin/diagnostics`（7 域：runtime/gateway/config_refs/engines/cloud/storage/tray；_guard_local+no-store+零副作用；异常项带 next_step）；cmdDoctor 网关运行时只读合并（与控制台同源一致）；控制台自助诊断卡（逐域+next_step 路由链接+[重新检查]）；reconcile/reset 显式隔离手动维护折叠区；故障注入三场景验收（端口占用/悬空引用/运行时缺失，零用户数据写入）。

## [0.1.41] - 2026-12-17

- 产品包 0.1.41（清理与 responses 剥离，#169）：**旧前端下线（工作单 39cc T1）**——`src/features/*`+`src/islands/*` 全量移除（A04 尾/A10 债随下线核销；活跃消费面 6 文件先迁 `src/lib`+`src/workbenches/{pools,settings}` 后删残余；构建链收敛 `build` 纯 `vite build`，islands 逐岛构建退役）；**Responses 转换族剥离（T2）**——12 符号+内部私有件迁 `atlasfabric_gateway/responses.py`（严格单向依赖，parity-only 零行为变更）；**Q38-7 收口（T3，方案 (a) 实现化）**——native 非 200 该候选终态原形透传（不切发不桥回；合规 JSON 错误体逐字达客户端，非 JSON/超长体走脱敏信封兜底），上游 Retry-After 头随终态透传，429 账号冷却写口保留；记账 direction 枚举钉（requests 表 v7 迁移补列：chat/anthropic/responses_native/responses_bridge，池行 native/桥自此可辨）；**台账同步（T4）**——#141/#144/#151 留痕关闭（#144 升级 SOP runbook 吸收主干）、排期 v3 0.1.40 已发标注、baseline A04/A10 核销。

## [0.1.40] - 2026-12-17

- 产品包 0.1.40（v0.1.40 云端+路由收口，#168）：**/v1/responses 原生直发（Q38，#167）**——provider 级 `native_responses`（契约 v1.7 激活 D4′ 预留位）生效，直发路径 `_openai_responses_path` 路径矩阵 + SSE 直通泵 + responses 用量入账；传输分流选择不变（D-Q38-1），直发失败不降级桥接（D-Q38-2），S2 无状态门控 4 顶上限（Q38-4）；**known-limitations #7 收口**——池面 OAuth 上游 429 → 账号冷却（`OAuthLedger.note_429` 记 Retry-After），`_cloud_oauth_pick` 跳过冷却中账号，池 429 与账号冷却联动语义翻转（R-O4-1 修订，测试翻绿）；**直发路径单锁快照**——`_snapshot_routing_state()` 以单 `_ADMIN_WRITE_LOCK` 事务取 engines/cloud/upstreams 三态，消除跨锁代际窗口（Q37R-1 锁纪律延伸至直发面）；**console 云端面板收口**——Device Flow 轮询闭环（状态机+两击式解绑）、接入源删除（两击式）/别名行内编辑（指纹 CAS）/余量探针与配额摘要结构化（百分比条，弃 JSON dump）+配额手动刷新/两步式添加抽屉/左列表状态灯与认证徽章/导航 模型池→路由池组；**版本戳同源（用户裁决）**——面板 dist 版本改读 `packages/product/package.json`，0.1.40 起 npm 版本与面板版本一致（console manifest 曾停更 0.1.34 致脱钩三版）。

## [0.1.39] - 2026-12-17

- 产品包 0.1.39（Q37R follow-up 锁纪律+测试鲁棒性，#165/#166）：**classify 锁纪律存量四面同修**——运行态组装（`_engine_runtime_states`→`classify`→`port_owner` lsof/fuser timeout=5s/引擎）移出管理写锁，锁内零进程 spawn 只做配置快照（Q37R-1 同款修法延伸至存量四面：`_pool_servable_view` 管理+数据面共用投影、`_handle_pools_dry_run`、`_handle_pools_status`、`_handle_pool_inference` 池转发热路径——数据面每请求押管理锁跑 lsof 最劣面收敛；engines_cfg 锁内快照传入，S5b #2 事务代语义保留，selection 输入零重读）；**测试鲁棒性**——s5b 同代一致性计数器栈过滤只计请求路径读（0.1.38 发布三连实证 flake 源消除，后台线程游离读不再误触发翻转点，请求路径恰 2 读不变量与混合代 TOCTOU 钉原样保留）。

## [0.1.38] - 2026-12-16

- 产品包 0.1.38（Q37 路由解释面与视觉缺省翻转，#161）：**视觉缺省翻转**——带图请求云候选未标 `supports_vision=true` 视为不支持（允许名单制：未打标/显式 false 均排除，仅显式 true 入 yes 集；local/profile 面不适用；2026-12-16 用户裁），`RuntimeView.vision_known_yes` 双键填充（读失败=空名单 fail-closed）；**路由解释面**——`/admin/pools/routing/explain`（`?dry_run=1`）四连问消融共用直连解析 `_resolve_direct_target`（不复制判断树），配置域锁内单次加载/classify 锁外/零秘密白名单透出，dry-run 补 vision 参与解释同判；**评审轮 Q37R 四项修复**（explain 锁内零进程 spawn——engine_states/classify 移出管理写锁、全快照显式传入零二读；vision_known_no 死代码删；元数据读失败 fail-closed 钉；Q03 语义残留命名对齐）；软偏好排序方案按用户裁决撤销（T3/T4 revert——「priority 池内唯一」使排序重排对合法池体恒为 no-op，确立两层分离原则：配置阶梯=偏好表达位，路由层不做隐形重排）；契约 model_specs 行翻转语义（允许名单+打标入口闭环：console 视觉勾选/provider-models tag）。

## [0.1.37] - 2026-12-16

- **server.py 按域拆分基建（P0-3=G3，D1 终裁占位）**：`atlasfabric_gateway/server.py`
  （6152 行）拆分为 `cloud_handlers.py`（云端 provider/OAuth 域）+ `pools_http.py`
  （模型池域+Responses 协议族）+ 留守入口/分发/plumbing/数据面核心——纯机械搬移，
  行为零变化（parity 对拍 34 格逐字同+全量单测+product-e2e 71/0/3 实证）。
- 分域双线门禁收编：cloud_handlers→cloud 域（线 A）、pools_http→routing 域（线 B），
  双线实现自 0.1.38 起步（D1 终裁）。
- 注入面：ServerDeps/CloudRuntimeState 显式命名空间（闭包局部态收拢）；AST 静态
  销账+运行时探针双层完备性判例（PS-1）。
- 无对外行为变化（拆分为结构性重构；缺陷现状逐字保留——A2/A5 修复归后续批次）。

## [0.1.36] - 2026-12-15

- 产品包 0.1.36（Q04 引擎状态及 start/restart 契约，#147，roadmap-review 80f28cf 裁决第二批）：restart 服务端原子动作（mgr 内 stop→start 组合，docker/foreign/sleeping/回滚语义全继承；单一 verdict）；`spec_match` 接管证据三值（进程/docker/adopt 三写点指纹，unknown 缺省防升级假报）——待重启标志清除双门（verdict.ok ∧ spec_match==match，F03 误清根因收敛）；CLI status 引擎摘要投影（三方对齐 CLI 面）；失败路径矩阵出证（六态×四维+reaper-409/sleeping 增格）；release-probe D6（直链超窗 npm-pack 旁路+④start-then-check，实域验证 0.1.35 全链 PASS）。

## [0.1.35] - 2026-12-15

- 产品包 0.1.35（Q03 模型池与路由，#145，roadmap-review 80f28cf 裁决第二批）：#21 两契约出证落地——上游鉴权 scheme 可配置（per-provider `anthropic_auth: x-api-key(缺省)|bearer`，池/直路/OAuth 切号/探针四站单写口，缺省逐字节兼容；Bearer-only MaaS 网关真实故障修复）+anthropic 原生面响应形状契约矩阵（passthrough SSE×双 scheme 逐字节透传钉+anthropic-version 恒发）；N13 媒体回落裁 a（带图请求排除显式 supports_vision=false 云候选，caps 未知不排除=保守缺省）；console provider 编辑器 Anthropic 鉴权头下拉；六核对面矩阵出证（斜杠 ID 三面+#7 池 429 双零痕迹）；known-limitations #2/#3/#7 Q03 复审收口。

## [0.1.34] - 2026-12-14
- 产品包 0.1.34（Q13 发布链韧性+0.1.33 验收收口，#142，roadmap-review 80f28cf 裁决第一批）：发布四态探针（元数据/制品/散列/安装；att 滞后单列；15min 有界退避；散列不符即停）/d1-release 断网与制品不可取仿真两景/d2-upgrade-paths 同件升级演练（同版本重装保留+残树自愈+跨版本真链腿）/doctor 补 runtime_marker_version 字段（C2 改判形）/runtime 版本戳机制复核无缺口/0.1.33 验收收口（collapse 裁决②+F03 spec 修归 owner 跨域件）。

## [0.1.33] - 2026-12-14

- 模型池标题支持折叠，保留首选摘要，可批量收放并在当前浏览器记住状态。
- 控制台支持直接新建和编辑模型池、预览插入顺序、拖动及指定位置调序。分开展示配置首选和 OpenAI 路由预估。调整六页导航与布局，窄屏用量表格可独立滚动。

## [0.1.32] - 2026-12-14

- 产品包 0.1.32（known-limitations 九项三态处置批，#138）：九项逐条对照 0.1.31 后代码实证复核——8 保留（接受态+依据/重审窗口标注；③缓解面更新 MP06 候选级 enabled）+1 失效（④闭环记录完成使命）；V3 出口判据③「仅存接受态」达成基线。零产品代码变更（版本位随处置记录推进）。

## [0.1.31] - 2026-12-14

- 产品包 0.1.31（Q01 双机验收收口+Q02 数据恢复+H1/H2 硬化；#136，Mac 契约 C1-C4 裁决）：restore 三相化 verify-then-switch（损坏备份拒切零变更+pre-restore 失败前快照）/F01 修复（备份 wal 入 manifest、restore 补全同代回填——已提交未 checkpoint 帧随恢复存续）/终态判据门 require_terminal（F04 退出 0 无终态不得判绿，CI 接门）/e2e 清理归属 token 化（F12 镜像 tag 本轮化+容器 ID 登记）/secrets 模板形态双写口拒收（H1，Mac M1 提案）/provider-update 未知字段 400（H2）。

## [0.1.30] - 2026-12-14

- 产品包 0.1.30（池重设计主块 MP03-09+探针路径首项；#127 原型已批/#133 实施/Mac 契约双裁决）：排序单写口（D12 稀疏保持）/候选选择器（D4 多选插入位）/创建编辑宽面板（D5/D8 CAS 单存草稿保留）/候选级启停网关侧排除+六预设（MP06 双契约）/批量勾选制（D9）/管理面实发测试（D10 1-token 显式触发）/Playwright 四视口双主题 24/24。

## [0.1.29] - 2026-12-14（正式发布） - 2026-12-14

- 发布链：tag `v0.1.29` @ `87093d7`（#129）；双端验收全件逐字同 sha256=`9694feb3…8d21`（tar 层 `0acf0cff…29e8`）；Mac darwin e2e 63/0/3（d0 黑盒步首链）；publish run 49148847624 success（无 staged 复现）；三验 PASS（复合判据/CDN 全件/install smoke）。
- 产品包 0.1.29（紧急插队块，#125 R1+R2；实施对齐 #127 MP01/MP02，评审 #128 F01-F10 全收编）：R2 探测假红三机理修复（探针模型单写口绝不硬编码/anthropic 列模型 /v1 适配/分阶段记录+五级分级+总体 overall/一致性对照测试期强制/池页连通语义共享）+ R1 池页呈现回归修复（profile 三支候选映射单写口/缺失候选显式标注绝不 undefined/默认完整配置队列+一键可服务模型清单管理面投影/池健康五态按配置首选对照/池发现补 profile.model）——pytest+31、Playwright 首块 3 场景、e2e common 黑盒步 3 断言。

## [0.1.28] - 2026-12-13（正式发布） — 2026-12-14

### 发布链记录
- **tag/Release**：`v0.1.28` @ main 合并提交 `5f5ff8e`（#124）；Release 正名资产 tgz+`.sha256`（验收原件直发，不重 pack）。
- **双端验收**：vince-pc 与 Mac 独立构建全件逐字节同 `sha256=9a34e3960c2398089d7aa5d50943e34879fd3752902fab123049ffe12c39ccbe`（60,286,603 B；tar 层 `6af6281fc34ef1864cbbc63ff2ca1ecabc6caeb0cf1fddccfe04006f9f1b54a0` 同）；Mac tgz 起跑 darwin e2e **PASS 60 / FAIL 0 / SKIP(platform) 3**（darwin 三套件真执行——#121 盲区双端关闭）。
- **publish**：run 49126893905 npm publish exit 0 但服务端 staging 未 finalize（复核超窗如实报）；重跑 49129239505 撞 `E409 previously staged`——**staged 态约 40min 后自行落账**，正源 time 在册、dist.integrity 与验收件逐字同。P1 入账：publish.yml 复核判据无 staged 分支（「写未落可安全重跑」结论在 staged 态误导）。
- **三验**：①复合判据 PASS（integrity/shasum/tag/Release 四对账全同）；②CDN 全件逐字同 PASS（完整重下 sha256 同；首测 11.8MB 截断件为下载面问题非内容面）；③install smoke PASS（正源装 0.1.28+doctor rc 0）。
- **评审链**：Mac fabric-reviewer 三轮（ffba108 阻断 D1/D3→8bcdb29 59/1 z2 期望反转→1238c43 60/0 终验过门）；D3 字节级 lint 双钉在 CI 自抓两处收编实证（stat_mode 注释字面 uname/z2 报文 $RC1 紧邻全角）。

- 产品包 0.1.28（e2e 平台分层实施，#121 方案 A）：单体 product-e2e.sh 收敛为编排器+三层套件（common 双端同绿/linux/darwin，common 平台 lint 门 CI 化，台账 SKIP(platform) 单列，步骤编号与对账口径保全）+ pytest 平台纪律首批（headless 两测显式注入，darwin 测试债清账）+ darwin 可移植性收编（Mac 复验 D1 stat_mode/D3 brace 全角 14 处+lint 双钉/M1/M2）——质量计划 P1 首块（Q01 前置）。

## [0.1.35] - 2026-12-13（正式发布） - 2026-12-13

- 产品包 0.1.27（linux ELF 助手对称贡献）：`contrib/linux/af-tray-helper` 工件入库（gcc 15.2.0 -O2，双独立编译逐字同 `b351737c…2663`，build-info 全记录）+ 白名单双树双锁 linux 侧兑现（staging 统一双树按 rt.name 锚定 allowKey）+ e2e 36b 缺席路径改显式覆盖——R-O6-5 linux/darwin 供应链对称收官。发布链：tag `v0.1.27` @ aa883c9，双端验收全件逐字同（30907ff2…902b/tar 层 bb478537…8ec），publish run 49095701243 success，三验 PASS（ELF 装树差异点实证）；零网络依赖对账链首次全程跑通（双 tarball 跨机预送，8 分钟对账）。

## [0.1.34] - 2026-12-13（正式发布） - 2026-12-13

- 产品包 0.1.26（runtime 升级自愈）：`ensureRuntime` 解包标记升版本戳——原实现 `.extracted` 在场即永驻旧 runtime，npm 升级后前后端必然 skew（0.1.25 Mac 真机实证 `/admin/cloud/*` 404=用户「云接入无法编辑/模型不显示」根因）；现版本不符即拆旧树重解包，旧 `'ok'` 标记视为陈旧 → 0.1.26 首启自愈一次免手动删 runtime；TDD 双测钉+既有幂等/0700/缺包三测不动。发布链：tag `v0.1.26` @ 2e5df7d，双端验收全件逐字同（114080d5…c7b/tar 层 47afb583…3ed9；跨机 tarball 中继解网络 5 败），publish run 49091780299 success，三验 PASS（CDN 读滞后 2min 等收敛+正源 install smoke）。

- 产品包 0.1.26（runtime 升级自愈）：`ensureRuntime` 解包标记升版本戳——原实现 `.extracted` 在场即永驻旧 runtime，npm 升级后前后端必然 skew（0.1.25 Mac 真机实证 `/admin/cloud/*` 404=用户「云接入无法编辑/模型不显示」根因）；现版本不符即拆旧树重解包，旧 `'ok'` 标记视为陈旧 → 0.1.26 首启自愈一次免手动删 runtime；TDD 双测钉+既有幂等/0700/缺包三测不动。

## [0.1.33] - 2026-12-13（正式发布） - 2026-12-13

- 产品包 0.1.25（M1 真机缺陷修正波）：①darwin 托盘无头门平台感知——`is_headless` 不再按 Linux DISPLAY 口径判 darwin 无头（0.1.24 真机实证 tray 静默 exit 0、图标不可现；Mac 评审通过+合入后 M1 免绕门复验 PASS）；②托盘菜单动作体接线（Bug C）——两托盘路径此前均未传 handler、动作静默 no-op，现接线 open_webui/copy_api_base（只读对，URL 口径与 open 命令/启动器 api_url 同源）+ owned stop_gateway（A08 双重防御），dispatch 未接线/异常改 stderr fail-visible，start/restart_gateway 设计张力另账；③JS 启动器 `start --tray` 旗标透传（Bug A）——parseArgs/buildStartArgs 全链补旗标位，e2e 新步 36g/36h 钉。发布链：tag `v0.1.25` @ bc11b5c，双端验收全件逐字节同（765314fd…5a38/tar 层 5a05ce58…f8e4/助手 09698c64…dca3 三对账全同），publish run 49069480270 复合判据第二战通过，三验 PASS（CDN 读滞后 2min 等收敛取证+正源 install smoke）。

## [0.1.32] - 2026-12-13（正式发布） - 2026-12-13

- 产品包 0.1.24（块13 收官审计）：0.1.x 各块挂账 18 项收官处置——A 类修复（enabled 单写口收敛/外部托管 key 端点移除三路径死锁收口（removal-only 免确认门）/docker container_port 真镜像端口契约通道/impl-line gate tests 豁免/publish.yml 复核步 20min+复合判据三态超窗报文/console favicon 与版本位四镜像同步）+ **docs/known-limitations.md 首发落地**（B 类九项文档化：趋势口径/dry-run 复用/声明面锁定/requested_model 闭环记录/托盘凭据面/deadline 上界/池路径冷却联动缺位/revoke 窄窗/bind-mount v1 口径余项）+ 安全评审波 11-12 批收编（PYTHONSAFEPATH 阴影包封门/fresh_port flake 根因修复均已随间发版上主线）。

## [0.1.31] - 2026-12-12（正式发布） - 2026-12-12

- 产品包 0.1.23（块12 O6 桌面托盘伴侣）：CLI 三入口（`atlasfabric open` 打开控制台 / `atlasfabric tray` 独立只读托盘 / `start --tray` 自有子网关全控随生灭）+ Linux SNI gdbus 驱动骨架（无头静默跳过不炸网关、三态图标推送、控制权分型——非自有网关启停重启不进菜单而非置灰）+ JSON 行协议双平台原生助手后端（协议单 Python 实现，darwin Swift / linux libgio C 同线格式；helper 缺席降级：linux gdbus 骨架回退、darwin 降级 no-op，绝不阻塞；在场即坏 fail-visible）+ 状态轮询三态映射（running/degraded/stopped 判定表驱动、5s 基值退避封顶 60s 成功回基值、状态读面零凭据、1MB 字节预算+读体硬截止、专用 opener 禁环境代理拒重定向）+ 助手源码入仓（contrib/macos/af-tray-helper.swift、contrib/linux/af-tray-helper.c——接口签名自运行时库内嵌 introspection 实证；二进制经双端编译 PR 锁 sha 入库，构建审计新增 magic-byte 白名单（空白名单当块封 N-O6-1 后门），发布时序=源码先行、0.1.23 不等工件（helper 缺席降级面即本版 darwin/linux 交付面，REV-O6-4 时序钉）、工件 PR 于本 PR 合入后独立线跟进）+ e2e 步 36（托盘协议链零桌面依赖：无头 SKIP/缺席降级链/在场即坏/假 helper 全链对真实网关）+ 本轮安全评审收口（状态请求零凭据、代理禁用、字节预算与 deadline、fresh_port 端口段修复抽出独立 PR）。

## [0.1.30] - 2026-12-12（正式发布） - 2026-12-12

- 产品包 0.1.22（块11 O5 Console 工作台重塑）：控制台 12 岛收敛为六区四字工作台（网关总览：双硬件遥测条 + 一键接入 + 趋势分布；模型池控：Switchboard 行内切主 + 编排抽屉三协议 dry-run；本地推理：Master-Detail 生命周期 + 参数表单 + 平台过滤目录；云端接入：Master-Detail + 预设快添 + 双凭据表单；用量观测：近24H/今日/本月三窗联动 + by_pool/by_model 双独立表；系统设置：密钥合一 + 三协议试验台）+ 暖炭黑/暖瓷白双主题贯通与侧栏主题切换 + 旧 Hash 路由自动重定向（旧链接全可达）+ metrics 分窗 day|month（网关本地时区自然窗）与 by_pool/by_model 双独立统计 + 能力包目录双平台感知（darwin 原生合成占位条目/Linux CUDA 区隔）与部署向导宿主自适应 + engines params 结构化参数透传（ctx_size/batch_size 校验 + argv 占位符替换，无 params 行为不变）+ 本轮安全评审收口（观测面共享钥匙门差异化降级与 no-store、pool_summary 写读全链脱敏与 fail-closed 投影、接入片段按目标格式序列化、工作台 CAS/生命周期纪律；终态批起同面发现只记账归收官审计）。

## [0.1.29] - 2026-12-12（正式发布） - 2026-12-12

- 产品包 0.1.21（块10 O4 OAuth 与 Provider 余量）：OAuth 账号池（合规公开 Codex 协议——PKCE/Device 授权、单飞刷新写先于用、传输型失败保留凭据待重试、端点终态拒绝落 expired 可重授权恢复；`secrets/oauth` 0600 目录/0600 文件锁内原子落盘；`/admin/oauth*` 掩码管理面绝无 token 明文）+ 账号级余量选号与 429 冷却切号（按余量降序、冷却 TTL 取 Retry-After 原值或缺省 5h 窗——与既有池冷却语义分立不变；无号可用回退静态 api_key）+ 余量三层可见（声明式探针零 eval 点号路径白名单 + Codex 原生 5h/周窗口查询 + 上游限流响应头白名单捕获，原始头值不落日志）+ requests.db v6 增 provider 归属列（启动前整代备份迁移、失败 fail-closed，备份面排除 oauth 凭据域）+ `/admin/quota*`、`/api/metrics/providers` 窗口聚合与 provider 级预算警戒线越线标注（仅标注不熔断）+ e2e 步 35（离线合成 OAuth 端点/限流响应头/聚合断言，CI 必跑非 SKIP）。

## [0.1.28] - 2026-12-11（正式发布）

- 产品包 0.1.20（块9 O3 双硬件工作台）：/api/gpu 双硬件画像并入（NVIDIA/Apple Silicon，工具缺失降级 unknown 不抛）+ engine_domain 平台化（darwin-arm64 零实例不再折叠引擎域）+ Docker 容器引擎形态（type:"docker" spec 校验/发射/classify/停止/清理/孤儿收敛，只处置 af-* 自有容器，docker 缺失 fail-visible）+ catalog 条目层平台门禁（platforms 不符拒装、synthetic_placeholder 占位镜像须 image_override、no-pull 政策持久化）+ 原地模型引用（宿主权重只读挂载不复制）+ 模型池 healthy 就绪联动（未就绪/不健康不吸池流量自动落云备用，非默认 health_url 支持）+ switch 裸 OSError 回滚补漏 + 引擎 idle_timeout_s 空闲自动归还 + 八批 commit 安全评审收口（bind-mount denylist/记账语义/健康门 fail-open 闭合等）。

## [0.1.27] - 2026-12-10

- 产品包 0.1.19（块8 O2 协议全桥）：OpenAI Chat→Anthropic /v1/messages 反向桥（原生直通短路+相邻同角色合并+thinking 映射+usage 三桶恒等）+ 无状态 POST /v1/responses（input items/扁平 tools 双向映射+标准 SSE 事件流；previous_response_id 400 fail-closed）+ 官方 openai/anthropic SDK 契约门禁（dev 依赖不进产物）+ 只读 atlasfabric connect 三目标接入片段；CI 测试 job 权限收敛 contents: read。

## [0.1.26] - 2026-12-10

- 产品包 0.1.18（块7 O1 httpx+池加固）：传输层换纯 Python httpx（供应商化白名单树+构建审计禁原生扩展；四段超时+A-B2 两段 read+A-B3 安全语义保真）+ 冷却双指纹（404 目标级隔离不连坐+401/403 端点级）+ 连续瞬态失败阶梯短熔断（15/30/60s+claim_probe 半开恢复）+ 池同端口双入口 /pool/<name>/v1/...（强制进池+记账原 model 名）+ D4 对等模型源（profiles 进池候选/<source>/<model> 寻址/裸名确定性解析/跨源同名禁解除）+ 记账安全收口（可信维=物理目标/展示面净化/路由模板化）。

## [0.1.25] - 2026-12-10

- 产品包 0.1.17（块6 冻结夯实）：冻结基线全量对标审计（4 域，A 类 22 项全闭合）——观测计账口径对齐（Anthropic tokens 含 cache_creation、SSE usage max-not-sum、TTFT=首内容 delta）+ 池转发语义加固（传输超时两段传导/Retry-After 双形解析与钳制/400 incompatible 切候选/云 base 双约定/池错误信封双协议/max_attempts 自动扩展）+ 引擎生命周期对齐（切换转移表/HTTP healthy 就绪门/env 保护键/秒退日志尾/health_url/并发切换钉）+ 能力包准入三维化（platforms 三态/参数门分能力型/内存门 fail-closed）+ 直路云重试（安全评审收口）+ 请求账 model 列记物理目标 + 契约快照内化（api-spec 入仓 + CI 漂移门）+ 测试隔离全局复位 + 块1–5a 回归矩阵进 CI。

## [0.1.24] - 2026-12-09

- 产品包 0.1.16（块5a 生命周期硬化）：reconcile 收敛孤儿卸载（重启后 removing 孤儿不再永久 503）+ 配置变更不自动重启语义显式化（漂移诊断事件）+ switch/start/卸载异常路径 stub 回归矩阵；e2e 步 31。

## [0.1.23] - 2026-12-09

- 产品包 0.1.15（块4 独立模型池）：pools.json 独立域 + 管理面五端点 + fabric-* 数据面（选择器/动作表/冷却半开/local 运行态）+ /v1/models 四源发现 + 写路径命名守卫（三条管理路径+导入 apply）+ 控制台池编辑页 + e2e 步骤 30（dry-run==实发显式相等/按序切/不改投/429 重试后切/400 不回落/409 零写入）。D5 记账：数据面 unknown_pool 400 偏离 IF 404 契约。

## [0.1.22] - 2026-12-09

- 产品包 0.1.14（块3 评审修复批）：SSE 扫描器完成判定读 OpenAI finish_reason（与桥接同判据，合规上游无 [DONE] 不再误记提前 EOF；多 choice 流须全部 choice 已 finish 方记终态、完成态即时计算、含糊/超限流回落仅认哨兵，捷径不掩盖截断）；采集行上限对齐桥接 1MiB（read1 分片常态下不再误报超限、usage 不丢，真超限仍 fail-closed）；cloud_path 单点定义；路由页健康徽标注释与交付行为对齐。

## [0.1.21] - 2026-12-08

- 产品包 0.1.13（块3 网关正确性）：SSE 首帧早于结束（read1 到帧即交）；流内失败记账一条（带内错误/提前 EOF/桥接截断分类，保留已发状态与用量，不重放）；扫描器两轮安全加固（完整行完整文法、超限 fail-closed）；包装响应 token 口径一致；短名与别名同一规范 ID；控制台坏节点维护解锁；网关 pytest 纳入 CI；e2e Mac 可移植；行内测试徽标绑配置指纹；cloud 域完整性诊断。

## [0.1.20] - 2026-12-08

- 产品包 0.1.12（块2 WebUI 同步与编辑安全）：App 级单一版本轮询（2s，版本驱动各页投影，去自建 5s 数据轮询）+ 焦点/重连对账 + 离线标旧；编辑中代变更横幅（只提示冲突、保留输入、禁止盲目重存）；保存回执绑代校验（落后代诚实提示）；失败分支透出 503 半代回执（S-4）；设置页配置完整性诊断卡（失败域 + 修复入口，块1 T8 界面承诺）；云端页过期修复（别名保存即重取、连接测试输入快照守卫）；product-e2e 步骤 29（双编辑者同代竞争/外部坏候选 integrity 回路/重启重取基线/version 端点无秘密白名单）。

## [0.1.19] - 2026-12-08

- 产品包 0.1.11（块1 配置提交及生效）：`PUT /admin/config` 多域同代组合提交（校验零写入、按域 CAS、凭据域最后落笔 + 冲突回滚防半代）；有效代一致性（管理读/数据面同锁同快照、实例标识 + `cfg-` 版本令牌 + 版本轮询端点，重启/回滚按实例+版本重取基线）；外部直改识别（`.integrity.json` 写基线 + 版本端点 `integrity` 逐域诊断 + 坏候选提交门禁）；控制台设置页真实脱敏契约（服务端生成意图写密钥）与路由页编辑快照；健康「待探测」三态 + 节拍回执；引擎声明语义钉住（改声明需显式重部署、stop 按账本归属、卸载冲突保留新声明）；七域读写者与生效矩阵文档。

## [0.1.18] - 2026-12-08

- 产品包 0.1.10（安全加固批次）：启动器全新 root 解包链 0700（`ensureRuntime` 独创 root/runtime/<rt>，存量 root 不回溯）；`requests.db` 文件本体 0600（既有库二次打开自愈、写入后不回退）+ `RequestLog` 自建父目录兜底 0700；网关运行环境声明 `pyproject.toml`（requires-python ≥3.11、pytest dev 组 ≥9,<10、testpaths）。

## [0.1.17] - 2026-12-08

- 产品包 0.1.9（A3 配置分层）：0.1.7 单文件 upstreams.json 首启持锁自动拆分为 profiles+bindings+secrets（原文件改 .bak 保留，回滚即恢复 .bak）；keys 值外移 `secrets/keys/<id>`（存储形 digest，写路径仍收 payload 形）。
- 管理面分层 CAS：`/admin/profiles` `/admin/bindings` `/admin/keys` 独立 revision 全量替换（冲突 409）；跨域写串行化 + 凭据槽位写后置（先双 CAS 后落槽，冲突不碰活跃凭据）；导入器 overwrite 保留管理员态（enabled/ingress/source/note）、既有 unbound 档案不拦无关导入、凭据槽位写在双 CAS 之后。
- 零起点脚手架：`atlasfabric init`（包内 config_templates 模板、已有配置/旧存储/锁占用 fail-closed exit 5/4）；配置参考文档 `atlasfabric config --help` 离线可查。
- 配置对比 CLI（用户第三批裁决 §A3）：`atlasfabric config export`（跨端脱敏导出——profiles 明文可携、bindings 只出形状、keys/secrets 只出 sha256[:16] 指纹）+ `config diff`（本机 vs 当前 schema/模板升级漂移；`--against` 他端导出对比；exit 0/1）。
- 桥接错误出站脱敏：上游回显凭据的错误 message 在 JSON 错误信封与 SSE event:error 帧出站前按已知凭据集 `[redacted]`。
- 观测面：`engine_domain` 能力改宿主语义（Linux 宿主零实例即见装机向导，不再鸡生蛋）；`/api/status` GPU 探测 TTL 缓存 + 0.5s 短预算（launcher 1s 窗口内必答）；健康探测一拍内到期条目并行（墙钟 ≈ 最慢单探）；导入分类含 anthropic 端点回环判定；导入确认表呈现决策字段（分类/默认开关/anthropic 声明）+ 来源机器标注随 apply 提交。

## [0.1.16] - 2026-12-07

- 产品包 0.1.8（④ 数据面收尾）：导入第二批两域 + 升级回滚演练。`/admin/import/preview|apply` 增 `domain` 三路分发（缺省 `config` 向后兼容）：`observability` 将 IF 请求日志/功耗/token 统计转换为聚合元数据台账（metadata-only 不搬原始行；security.db 元数据转换计数、keys 域绝不写入）；`packs` 导入已装包清单 + AF catalog 比对（不搬权重、不写引擎/密钥）；两域同源指纹重复导入 noop，预览指纹绑内容摘要。
- 启动钩子 fail-closed：旧 schema `requests.db` 打开前整代备份（config 五件 + 库含 `-wal` 成对副本，0700 tmpdir 原子落盘），备份失败即启动失败；未来 schema 不降级；新增 `upgrade` 演练机件（migration_pending/backup/restore）。
- 控制台导入卡三域分段选择（配置/观测数据/已装能力包），域切换即作废预览；观测域渲染聚合摘要，包域渲染清单 + catalog guidance。
- 质量：网关 437 全绿（+77）、控制台 settings 37 项 + 构建、产品 e2e 步骤 26–28（观测域/包清单域/升级演练，RED 取证于 0.1.7 制品失败点 26a）。

## [0.1.15] - 2026-12-05

- 修复路由页样式文件末尾规则缺失的闭合大括号（浏览器 EOF 自动补齐掩盖，视觉零变化）；新增全仓 CSS 括号平衡测试防复发。

## [0.1.14] - 2026-12-03

- 路由页改为可插拔岛：宿主按视图激活时挂载，离开视图即静默；面板订阅宿主事件并在卸载时退订。网关未提供岛资源时整页回退原状。
- 路由面板仅在视图可见时取数；隐藏挂载零请求。结果提示条样式随岛自带，不依赖模型页样式。

## [0.1.13] - 2026-12-03

- 控制台新增路由池面板和共享读取客户端。池开关和策略按修订号单独提交；候选变更先校验并预览两种协议，再提交。遇到并发冲突时提示重新选择，不覆盖其他编辑者的修改。
- 卡片与链路树共享同一份快照；轮询在离开路由页或页面隐藏时暂停。冷却时间和圆环按实际流逝秒数递减。本段尚未切换宿主页面。

## [0.1.12] - 2026-12-03

### Added（P2 槽位10：云端岛迁移——首个双挂载共享 bundle，plan §5 smallest-first 第十槽）

- 云端岛 bundle（`src/islands/cloud.tsx`，单文件双挂载、共享一个
  QueryClient）：region A = config 页云端厂商面板（挂载点
  `#af-island-cloud-main`，legacy cloud.js 全量接管，js_suppressed:
  ["cloud"]）；region B = models 页云端模型组（挂载点
  `#af-island-cloud-models`，legacy cloudRenderModels + inference.js
  cpm-toggle 委托收编）——两区共用 `['cloud-providers']` 缓存，任一侧
  策展动作 invalidate 后两侧同刷（行为测试锁定：region A 重取一次
  同时更新 region B）；
- region A（CloudPanel，26 测试）：Provider 表 + 预设/手动双添加表单
  （test-gate 门禁 + 字段变更失效纯更新）、发现/重载、策展面板（发现
  候选勾选、已声明管理、视觉标签、调用名复制）、属性/别名/编辑三模态
  （M2-T4 diff 语义：空值→显式 null、探针确认文案 verbatim、冲突分
  窄/宽两路）、删除确认；UI.toast 有意 delta → 页内 note 条堆栈
  （role=status，上限 5）；
- region B（CloudModelsGroup，12 测试）：厂商分组卡（已连接/未连接
  徽章 + 前往连接与密钥）、行集 = enabled_models ∪ model_specs ∪ 注册
  表（候选不进行集）、勾选非受控（重取不回滚点击）、#103 详情降级
  （身份只放名称行，池/协议证据进 details）、P1a 厂商 chips（>1 厂商
  才出，roving 键盘，持久化 iff_cloud_provider）、计数徽章
  #cloudModelCount 壳接缝命令式写（缺失 fail-soft）；
- 触发接线（legacy 同形）：region A tabRenderers['tab-cloud'] + store
  tab_active（isGroupActive 主路径 / tabId 内容 id 兜底）；region B 无
  tabRenderer 槽，tab_active（isGroupActive('tab-inference') 主路径 /
  tab-models 壳 id 兜底）；进入视图重取带缓存守卫（首次挂载由 enabled
  翻转自然取数，不双发）；
- typed client 扩展（`src/api/cloud.ts`）：provider-models/alias/update
  三端点 + 冲突分类（窄/宽）+ 探针错误族 + buildCloudPoolIndex /
  unionCloudModelIds / summarizeProviderTest 纯函数（34 测试，前序提交）；
- `cloud.css` 仅含岛自有 .af-cloud-note* 类（cp-/cpm-/if- 全复用 shell
  全局，零全局类名重定义）；`build-islands.mjs` 岛清单 +1。

## [0.1.11] - 2026-12-03

### Added（P2 槽位9：状态总览岛接管——第二个裸岛，plan §5 smallest-first 第九槽）

- 状态总览岛（`src/islands/status.tsx`，挂载点 `#af-island-status-main`）：
  **第二个裸岛**（meta.bare——section#tab-overview 壳在 fragment 内保留，
  岛 div 置于其内；非裸形态会生成重复 tab-content 壳，同 models-main
  配方）；legacy overview.js（884 行）整段接管
  （js_suppressed:["overview"]），bundle 复用 status 资源名；
- 遥测带 shell seam：#telemetryRail 是 shell 级全局元素（所有 Tab 可见），
  面板经 store sync_meta 订阅**无条件命令式刷新**（不随视图 active 门控，
  legacy renderRail 同款）——设备快照供数（unified/VRAM 标签、预算刻线
  over-physics、能力门控段显隐、pwr/clock 无额定值不缩放、temp 90°C 分母
  --visible-tracks）、device 缺失时 legacy gpu 映射回退（行为不变）；
- 活跃模型卡（§C3 无 uptime）：主名 = served_name（内部名进 title）、
  引擎徽标/端口/context（fmtCtx）/精度 dl；运行卡 Stop/Sleep/Wake、休眠卡
  仅 Wake；空态「无活跃模型 + GPU 空闲 + 前往模型」；卡片操作一律引导
  模型页（read-mostly 纪律，note「在推理页操作」）；
- 态势卡：今日请求 UTC 累加（local+cloud 双 scope、字符串数字按数不拼接、
  F12 尾点==UTC 今日才入今日桶）；F-F 已保留警告数（15s TTL、inflight
  去重、30s 挂死接管、失败 ≥2 muted+title 陈旧标注、缓存值回填不闪
  「—」）；空闲快捷项（history 成功态 + 在目录去重 ≤3 + served_name 展示，
  有活跃服务即隐藏）；最近五条（1h 口径空态文案、状态徽章 ≥500 crit /
  ≥400 warn）；
- 请求趋势 sparkline（近 7 天，非 24h——后端仅按日聚合）：token_stats
  store 优先 + window.__TOKEN_STATS__ 回退；F12「req · 今日」尾点口径；
- 最近异常 top3（15s TTL 缓存、失败展示缓存否则「异常数据暂不可用」、
  sevClass/sevIcon 级别徽章、zh-CN HH:mm）；
- 设备遥测卡：能力门控行显隐（未声明能力 → 「未声明可采集的指标」、
  device 缺失 → 「设备遥测不可用」）、null 值「暂不可用」、新鲜度徽章
  （F4：1s 本地走表 active 门控、>30s 过期、无采样「新鲜度未确认」）；
- 系统维护四操作（legacy doSystemOps 严格判定同形）：释放 GPU / 强制
  重置显式确认（文案 verbatim、取消零请求）；reconcile / reload-config
  直执行；200 不可解析 = 「操作结果无法确认，请刷新状态核对」；内嵌
  status:error 链不报成功；release 白名单（switched/already_active）+
  非 idle 落点「释放未完成（落点）」；reload 部分失败计数 + 仍刷快照；
  reconcile 状态后缀；全部失败「操作失败: 」前缀 + 上游诊断 120 字截断；
  toast → 页内 note 条（role=status，aria-live）；
- 类型化客户端（`src/api/status.ts`）：GET /api/anomalies（top3 与
  severity=warning 计数）、POST /switch|/reset|/reconcile|/reload-config
  契约与 SYSTEM_OPS 确认文案单源；
- vite-env.d.ts 补 store.deviceSampleAge / window.__TOKEN_STATS__ 接缝
  类型。

### Changed

- api-spec（InferFabric 联动，槽位9）：/reload-config 响应补 `failed`
  数组字段（部分失败计数口径入契约）。

## [0.1.10] - 2026-12-03

### Added（P2 槽位8：模型工作台岛接管——首个裸岛，plan §5 smallest-first 第八槽）

- 模型工作台岛（`src/islands/models.tsx`，挂载点
  `#af-island-models-main`）：**首个裸岛**（meta.bare——引擎区是常显内联
  内容，view-sub 需 .on、tab-content 需 .active 的包裹形态都会让它不可见；
  裸岛 snippet = css link + 裸 div + module script）；legacy inference.js
  （836 行）整段接管（js_suppressed:["inference"]），bundle 复用 models
  资源名，monKpis 栏 / 云端组（cloud.js 在役）/ 部署入口留壳；
- 引擎页内 Tab：固定序 ENGINE_ORDER → 未知引擎字母序 → other → 云端恒
  末位；默认选中 = 固定序首个含运行/休眠模型的引擎 → 首个存在引擎 →
  云端；iff_models_tab 持久化 + 会话选中态优先（分类消失回退默认决胜）；
  切 Tab 零取数；单一分类隐藏 Tab 栏；Arrow/Home/End 键盘导航；
- 模型卡：主名 = served_name（内部名进 title）；运行/休眠卡 4 槽
  （端口/uptime/精度/场景）、停止卡塌缩 2 槽（模式/精度）；Sleep 仅
  vllm；场景徽标 default 灰显、非 default 琥珀；uptime = 客户端会话时长
  （刷新归零，legacy _startedAt 同款，进入页首渲染锚定、快照重渲染时刻
  取样——离页挂载不起表）；
- 建议启动主色纪律：仅 GPU 空闲时推荐独占组首个停止卡（输入序），整页
  唯一 btn-pri + 「建议」徽标（status 缺失按非空闲处理，宁可少推荐）；
- 在池提示（E2-B1 同源）：GET /admin/model-pools → kind=local 候选索引
  （云端候选绝不落本地卡），池 chips（priority null → 「—」）+ 「在池
  N →」跳路由页；无池零池 UI（避免「不在池 = 异常」误读）；取数失败
  静默降级（提示性 UI）；
- 生命周期操作契约（legacy doModelAction 同形）：显式确认弹窗（stop
  danger，文案 verbatim）；switch 200 内嵌失败不报成功——受管闸 hint
  优先 + 「。下一步：」后缀、回滚成功/落点不符强制快照；stop/sleep/wake
  200 内嵌 status:error 不能报成功、body 不可解析 = 结果无法确认；全部
  失败统一「操作失败: 」前缀（legacy 单一 catch 口径）+ 上游诊断截断；
  成功 forceRefresh；
- 场景弹窗三阶段（GET scenarios → GET preview → POST tune）：diff 行
  （String 相等判 changed）+ issues 原文 + clamp_notes 「⚙ 」前缀 + 重启
  警告 verbatim；应用成功本地刷新 scenario_active 徽标 + forceRefresh；
  failed_* 走 HTTP 500 → 「应用失败: 」；UI.toast → 页内 note 条
  （role=status，aria-live）；
- 孤儿动作桥：云端组与部署入口的 data-action 委托原属 inference.js——
  岛在 #tab-inference（缺省 document）补委托：goto-deploy（navigate
  ('config','packs') + packs 岛 details.af-deploy__ext / legacy
  .pack-ext-details 双形态轮询展开 + 60ms 滚动）、goto-cloud-connect、
  cpm-toggle（label 双触发守卫 ev.target===checkbox 同款）；岛内按钮
  不用 data-action，与桥零交集；
- 模型操作/在池/场景类型化客户端（`src/api/models.ts`，契约源
  InferFabric api-spec /switch|/stop|/sleep|/wake + /admin/tune/* +
  /admin/model-pools GET）；
- `apiErrorMessage` 共享错误提取（ApiError JSON body error‖message‖HTTP
  状态短语；非 JSON body → HTTP 状态短语——legacy 同款，不透出 HTML
  错误页原文）；
- vite-env.d.ts 补 store.set / forceRefresh / window.doCpmToggle 接缝
  类型。

### Changed

- api-spec（InferFabric 联动）：/admin/tune/scenarios|preview|tune +
  /admin/model-pools 四路径与 7 个 schema 入库；SwitchResponse 补
  rollback/reason_code/message/kind/hint/action/error 全量字段（issue #49
  自解释载荷 + legacy 取值链 hint→error→message 中间位）；schema.ts
  重生成同步。

## [0.1.9] - 2026-12-03

### Added（P2 槽位7：请求工作台岛接管——嵌套 sub 岛，plan §5 smallest-first 第七槽）

- 请求工作台岛（`src/islands/requests.tsx`，挂载点
  `#af-island-requests-main`）：**嵌套 sub 岛**（tab-requests 壳内
  section[data-sub=main] 换装，槽位1 anomaly 同款嵌套配方；ISLANDS
  bundle="requests" 复用资源名，mount id 独立）；switches 子页留 legacy；
  legacy requests.js（669 行）整段接管——窗口/状态/模型/客户端/搜索五路
  过滤经 ifRouter 单源（navigate → route_params 回流），深链 parseHash
  初始参数；
- 过滤先于分页契约：total/failed_total 同快照；分页固定首响 until 锚点
  （翻页/深页同快照，固定窗口标注）；Live 5s 轮询仅第一页、不带 until
  （滚动窗）、在途单飞；同键在途去重（保留有效性，7.12.17 语义）+ seq
  迟到丢弃 + 离页守卫 + loadedKey 命中不重发（until 锚定后 tab 重进按
  固定窗口快照刷新——legacy key 含 _until 同款）；
- 列选择 iff_req_cols 持久化（至少一列守卫、损坏偏好过滤去重）；Live
  开关 iff_req_live；窄屏 ≤720px 恒渲染优先级三列（时间/状态/模型）；
- 行展开：req_id/模型/耗时/Tokens/缓存/客户端 + 池安全投影（name/
  route_kind/target_port/retry/fallback，无池 → 「池 —」）+ 异常关联
  （模型+状态码+±300s 最近推断，标注「按模型/时间推断」——anomaly ring
  无 req_id 直连）；键盘 Enter/Space 翻转、aria-expanded、tabindex；
- 状态徽章沿用 legacy 三级（ok/warn/crit，未知中性不冒认 2xx）；骨架/
  空态/错误态 + 重试；
- 请求日志端点类型化客户端（`src/api/requests.ts`，契约源 InferFabric
  api-spec /api/request_log window 模式 + /api/anomalies 有界环；查询串
  拼装与 legacy buildQuery 逐一同形）；
- `window.ifRequests` 公共 API 保留（expand/collapseAll/refresh）；
- 状态徽章复用 legacy 全局 `.badge` 类（岛样式零全局类名重定义——岛 link
  全局生效会改写无岛页面的同名牌）；搜索提交走原生 change（Enter/失焦，
  legacy 同款），逐键输入不触发 navigate。

### Changed

- `vite-env.d.ts` 补 legacy 接缝全局类型：store.get 快照读（local_models
  模型目录）与 ifRouter（navigate/parseHash）声明。

## [0.1.8] - 2026-12-02

### Added（P2 槽位6：用量页整页岛接管——首个 view 级岛，plan §5 smallest-first 第六槽）

- 用量页岛（`src/islands/usage.tsx`，挂载点 `#af-island-usage`）：首个
  **view 级岛**（无 data-sub，根节 tab-content，哈希 `#/usage`，组键
  `tab-monitor.usage`）；legacy usage.js 整页换装——窗口分段（1h/24h/
  7d/30d）驱动 monitor-report + device_power 双源两路落定渲染；
- KPI 语义（不冒认）：无计价证据 → 「未计价」徽章不画 ¥0；partial →
  「部分未计价 · 下界」；cache_share 无分母 → 「暂无数据」不画 0%；
  加载态 → 「—」占位；截断横幅如实标注扫描上限；
- 趋势堆叠图：自包含 SVG（岛 bundle 不依赖全局图表库），本地 #2563eb /
  云端 #b45309（IFCharts 固定序 hex 钉死，dark/light 同值）；7d 4 桶/组
  合成日图；unknown 不入图、另作覆盖说明；悬停逐桶读数 + 分桶读数表；
- 模型分解：location=unknown 不进表（2026-11-29 裁决）；客户端分解：
  unknown=待认领（识别按钮 data-claim="unknown"——认领流 document 级
  委托与 iff-agents-changed 派发由在役 legacy monitor.js 承载，岛监听
  强制重取）、unidentified=历史只标注；
- 电费卡：GPU 板卡功耗估算（非整机电费）；来源/聚合覆盖区间披露（与
  所选报告窗口系统性错位）；缺测桶如实标注；云费与电费单列不求和；
  有意偏差：电价 sub 仅覆盖可用时展示（legacy 有价即示——覆盖不足旁挂
  电价易被误读为有效计费）；
- report 失败 → 整页失效（上一窗口数据不挂新窗口名下）；power 失败
  单独降级不拖垮整页；M1 同窗在途去重（30s 兜底）+ seq 迟到丢弃；
- 用量数据端点类型化客户端（`src/api/usage.ts`，契约源 InferFabric
  api-spec「用量数据」段）。

### Fixed

- openapi `MonitorReportSeriesSide` 定稿为对外五键：内部 `cost`/`priced`
  出报告前已剥离（spec 误记会使下游按 undefined 读成必填 number），
  计价统一走 `cost_estimate`（number|null，unpriced 桶为 null 不归 0）；
  schema.ts 重生成同步。

## [0.1.7] - 2026-12-02

### Added（P2 槽位5：授权设置页整页岛接管，plan §5 smallest-first 第五槽）

- 设置页岛（`src/islands/settings.tsx`，挂载点 `#af-island-settings`）：
  legacy settings.js 四卡整页换装——授权设置（active/policy/enforced
  三态分立徽章 + 按 policy 渲染按钮）、Key 保护密码（首设零凭证 /
  两跳会话改密）、网关控制（缓存/自动切换开关 + 限流只读徽章）、关于；
- 授权开关：写前确认弹窗（文案 verbatim）；全吊销守卫（active +
  key_count=0 拒绝开启，先引导建替换 key）；一次性 key 明文只经文本
  渲染，代次守卫丢弃迟到响应，Esc/切页/刷新即清空；复制走 clipboard；
- Key 保护密码：pwBytes 用 TextEncoder（UTF-8 字节，4 个汉字=12B 合法）；
  首设 `/admin/security/console-password`（issue #47 零门槛）；改密两跳
  `/admin/keys/login`（换会话+CSRF）→ `/admin/keys/password`
  （X-CSRF-Token 头）；密码只进三个请求体；
- legacy 双触发器接管（packs 岛同款）：tabRenderers['tab-settings']
  （forceRefresh）→ status 重取 + seq 自增清明文；tab_active 进入重取、
  切离清明文；网关控制卡走 sync_meta 订阅重渲染；
- 设置页端点类型化客户端（`src/api/settings.ts`，5 端点）。

### Fixed

- openapi `policy` enum 补 `pools`（服务端 key_store CHECK 约束实际
  三值 off/pools/all，spec 漏第三值；schema.ts 重生成同步）。

## [0.1.6] - 2026-12-02

### Added（P2 槽位4：部署向导 + 旧版部署表单随 packs 岛接管，plan §5 smallest-first 第四槽）

- 部署向导五步流（`src/features/wizard/`）：能力 → 框架 → 部署方式 →
  搜索 → 参数一键。引擎/部署方式按本机平台收窄（服务端 options 为
  Python 侧不可绕过事实源）；未安装引擎禁用并指向「能力包」；
  local-dir 本版本未接线——禁用并明示，不出走不通的通道；
- 搜索：ModelScope GGUF 300ms debounce + 陈旧回调不写状态 + 分页
  （加载更多）；失败可见提示不崩；
- 一键装载：装载名默认 `org__name`（与下载落盘目录一一对应，install_yaml
  glob 恰命中产物）、NAME_RE 校验（拒 `..`）；/local-models 判重（已配置
  跳过下载）→ 下载（select_file 量化变体 picker）→ 2s 轮询 →
  /admin/packs/install（legacy 流 = install_model：装载不启动服务，不走
  /deploy）→ 可选开机自启（显式勾选，默认关）；在途序列 token——重置/
  关闭/切出即失效旧回调并停轮询；
- 旧版部署表单（`src/features/deploy/`，`<details>` 折叠区承载）：
  /deploy 与 /pull 后端对逻辑失败也返回 HTTP 200——必须判 status
  （deploy 成功仅 {switched, already_active}；pull 成功仅 {pulled}）；
  重型操作显式确认（GPU 资源承诺 / 网络磁盘密集），取消零请求；
  in-flight 不定进度消息（不伪造百分比）；成功 deploy →
  store.switchTab('tab-inference')，pull 成功 → forceRefresh；
- 部署向导契约端点类型化客户端（`src/api/wizard.ts`，7 端点 +
  wizardErrorInfo 错误提取——body.error ‖ body.message ‖ HTTP 短语，
  select_file choices 结构化透出）；
- packs feature 扩展：`#pkCatalog` 目录锚点 + 头部「部署向导」入口
  （onOpenWizard 回调）；
- 岛入口组合（`src/islands/packs.tsx`）：WizardPanel 条件渲染
  （open=false 即卸载 = resetWizard，切出子页即停轮询）；packs-catalog
  方式 → 关闭并滚动到 #pkCatalog；装载成功 → 重取 packs-status；
  DeployPanel 静态恒渲染（无 snapshot 依赖——legacy deploy.js 同款）。

### 备注

- InferFabric 服务端配套（packs 岛 js_suppressed=["deploy","wizard"] +
  部署向导 5 路径/11 schema 入 openapi）随 InferFabric 仓库同槽位分支
  落地，见其 PR 说明。

## [0.1.5] - 2026-12-02

### Added（P2 槽位3：packs 页岛迁移，plan §5 smallest-first 第三槽）

- packs feature（`src/features/packs/`）：PacksPanel——能力包生命周期
  （下载 · 装机 · 卸载 · 进度）：装机状态列表（阶段标签 9+1+3 全集，
  未知阶段中性回退原文；**绝不伪造下载字节数/百分比**；failed 行自解释
  ——原因 + 下一步动作，kind=download 给重试）+ 目录表（懒加载一次，
  join status 判操作；能力/标签徽章）+ 装机策略表单（≥1 B 与
  [1024,65536] MiB 校验；激活期间不回填聚焦中的输入）+ 自定义包安装
  （capability 服务端只收 llm/vl/embedding——legacy 下拉 7 项与之相悖，
  按服务端契约收敛，有意 delta；sha256 可选）；
- 卸载流：预览 → 显式确认弹窗（候选清单 `pool ← model` + 「最终候选
  引用以服务端执行时重新计算为准」）→ confirmed:true；预览失败绝不
  提交；409 只报错不自动重试；401 专用提示；在途防双击；
- 轮询：激活期间 3s 重取 status（legacy POLL_MS=3000 同值，切出即停；
  legacy 头注释「2s」为注释漂移，以代码为准）；
- `/admin/packs/*` 类型化客户端（7 端点；issue #49 自解释错误载荷
  结构化透出——message 人话优先 / kind / reason / action / affected_pools）；
- 岛入口 `src/islands/packs.tsx`（挂载点 `#af-island-packs`，双触发器
  同款：forceRefresh 槽 + tab_active——激活重取 status+policy，目录
  懒加载一次不随刷新重拉）；
- 岛构建清单扩至四岛（+ packs）。

### Fixed（P2 槽位2 审查收尾，0.1.4 补录）

- connect：close()/Esc 同步清一次性 key 输入的组件态内存；进页双取
  security 元数据（「鉴权」页新建密钥后切页即可见）。

## [0.1.4] - 2026-12-02

### Added（P2 槽位2：connect 页岛迁移，plan §5 smallest-first 第二槽）

- connect feature（`src/features/connect/`）：ConnectPanel——本机客户端接入
  （Claude Code / Codex 配置托管）：只读状态行（managed/unmanaged/
  missing_file/missing_directory/conflict × target 四态文案）+ 托管/回退
  显式确认弹窗（expected_revision CAS；key 下拉取 security 元数据首个默认，
  一次性明文 password 输入——请求发出即清空、关弹窗/切页即清空、绝不回显）+
  409 专用提示重读重确认（绝不自动重试）+ 401 专用提示不被通用错误覆盖 +
  写入后提示需重启客户端 + 手动接入示例（origin 派生 Base URL + 剪贴板
  复制含 selection 回退链）；
- `/admin/connect/*` 类型化客户端（status/apply/rollback；confirmed:true +
  snake_case 契约体，契约源 = InferFabric openapi）；
- 岛入口 `src/islands/connect.tsx`：挂载点 `af-island-connect` + legacy 双
  触发器接管（forceRefresh 槽 + tab_active：进页重取、切离经 activeSeq
  事件序号清一次性输入——同值切离事件也不漏）；
- 岛构建清单扩至三岛（security + anomaly + connect）。

## [0.1.3] - 2026-12-02

### Added（P2 槽位1：anomaly 页岛迁移，plan §5 smallest-first）

- anomaly feature（`src/features/anomaly/`）：AnomalyPanel——服务端
  category/severity 过滤（query 参数重取，legacy `/api/anomalies` 同款）+
  汇总 tile（服务端过滤结果的严重度分布，点击切换过滤）+ 客户端全文搜索
  （200ms debounce，匹配 message/model/category，不触发重取）+ 防御性 ts
  降序 + 严重度双编码（SVG 图标 + 文字，零 emoji）+ critical 行低透明度
  tint + 双空态分立（被滤空 ≠ 真的没有）；
- `/api/anomalies` 类型化客户端（since=0&limit=100 默认载荷，可选过滤参数）；
- 岛入口 `src/islands/anomaly.tsx`（挂载点 `#af-island-anomaly`）+ legacy
  头部刷新按钮桥接 `window.doAnomRefresh`（invalidateQueries）；
- 岛构建清单扩至两岛（`build-islands.mjs` ISLANDS = security + anomaly），
  逐岛独立 bundle 契约不变（dist/islands/{security,anomaly}.{js,css}）。

## [0.1.2] - 2026-12-02

### Added（P1b：security 页全链路——接缝首例，plan §5.1）

- security feature（K2 `src/features/security/`）：三态分立徽章（active/policy/
  enforced，off 恒标注「迁移宽限，非无需鉴权」）/ 密钥清单 + 吊销（最后一把
  confirm 警告）/ 创建密钥 + 一次性明文回显（关闭即从 DOM 清除，不入存储）/
  401 统一提示；变更后一律重读 status（不凭变更响应推断实际鉴权）；
- `/admin/security/*` 类型化客户端（apiFetch + openapi 生成 schema 类型）；
- 岛入口 `src/islands/security.tsx`（挂载点 `#af-island-security`，岛内自持
  QueryClient）+ 岛构建 `vite.islands.config.ts`（ES 自包含 bundle →
  `dist/islands/security.js(+css)`，emptyOutDir=false 与整页构建并存）；
- console 依赖 `@atlaswork/atlasfabric` workspace 接线（shared Badge/Button/Card
  首个真实消费方）。

## [0.1.1] - 2026-12-02

### Added（P1a：F1–F5 共享层骨架，plan §4）

- F1 token 单一源：`src/styles/tokens.css`（自 InferFabric fragments/style.css 逐字拷贝 +
  溯源头，D4 迁移期「新增 token 只进包内单一源」规则）+ 双向 parity 测试
  （`:root`/`[data-theme="light"]` token 集合与旧 style.css 严格相等）；
- F2 基础组件：Button（af-btn primary/ghost/danger）/ Badge（ok/warn/crit/info/neutral 语义色调）/
  Card（head/title/actions/body 结构区）+ BEM-lite components.css（全部 token 驱动，K5）+ 组件测试；
- F3 类型化客户端（console）：`apiFetch`（ApiError 封套 + ETag 透出）+ `SnapshotClient`
  （If-None-Match 条件请求 / 304 保持现显示 / 乱序守卫不回写——legacy store.js:48/:130 语义等价）+
  `useSnapshot()`（TanStack Query，3s 轮询 = legacy 间隔，keepPreviousData）；
- F5 EChart 封装：实例生命周期归封装所有（K3）——init/dispose/resize/setOption(notMerge)，
  svg renderer，主题切换重建；
- 契约代码生成接线：console `gen:api`（openapi-typescript，源 = InferFabric
  `api-spec/openapi.yaml`，产物 `src/api/schema.ts` 入库，CI 不重生成）。

## [0.1.0] - 2026-12-02

### Added

- P0 脚手架：npm workspaces（`packages/atlasfabric` 可复用包 + `packages/console` 控制台 app）；
- Vite + React 19 + TypeScript + ESLint(flat) + Vitest；
- dev 9173（strictPort）/ preview 9174（D9 端口裁决）；
- 单文件构建（vite-plugin-singlefile）——对齐 InferFabric 网关单 HTML 伺服与 token 注入契约；
- `packages/console` 独立 0.1.x 版本行：tag `console-vX.Y.Z` 为 dist-sync 触发源；
- `scripts/dist-sync.sh`：dist → InferFabric `dist-sync/auto` 固定分支幂等 PR（本地 gh 凭证，§5.2）；
- GitHub Actions CI：npm ci + lint + test + build（actions SHA pin）；
- footer 常显 dist 版本（`__APP_VERSION__` 构建注入，§5.2 版本可见）。

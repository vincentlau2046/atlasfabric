# @atlaswork/atlasfabric 更新日志

格式参照 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)；版本号遵循 semver，`0.1.x` 期间只升 patch 位。

## 0.1.87（2027-01-02）（Ubuntu/Linux 原生托盘助手 GLib/DBus 崩溃修复与 GNOME 实机对齐）

- 修复 Linux `af-tray-helper` 在 Ubuntu GNOME（`ubuntu-appindicators`）下因 `GVariantBuilder` 误传 `g_variant_builder_end` 导致 `GetLayout`/`GetGroupProperties` 触发 `GLib-ERROR` 立即崩溃的问题，同步修正 `GetLayout` 返回签名 `(u@(ia{sv}av))`、菜单子项 `label` 填充、`Event` 四参 `(i&svu)` 解包、`EventGroup` 与 `menu_vtable` 属性 getter。
- 内嵌 22×22 ARGB32 三态 `IconPixmap` 与 `ToolTip`/`Activate`，新增 `StatusNotifierWatcher` 重启自动重注册；于 `vince-pc` 确定性重编（SHA-256 `7e8a860a…aaf2`）并更新白名单，GNOME 桌面实机验证零 GLib 警告、零崩溃、菜单展示与点击事件全通；Linux 剪贴板动作增加 `wl-copy`/`xclip`/`xsel` 回退。

## 0.1.86（2027-01-02）（本地推理 LLM 显式纳入模型池管理与配置/可用分离）

- 本地引擎新增可选布尔字段 `pool_managed`（默认 `false`，仅 `task=llm` 可开启）；控制台「本地推理」页新增独立「纳入模型池管理」勾选与列表徽标，仅变更该开关立即生效且无需重启引擎。
- 修复 `GET /admin/pools/catalog`（`engines`）与控制台 `PoolsCatalog`（`local`）键名失配导致本地模型无法被模型池选入的缺陷；配置与可用态严格分离，已配置可启停且 `pool_managed=true` 的本地 LLM 引擎在停机态即可选入模型池编排（未启动时路由判 `local_not_ready` 并按策略回退，启动就绪后自动接流）。
- 显式设 `pool_managed=false` 时运行时以 `local_not_pool_managed` 排除而不破坏既有池配置；选择器空态与池编辑混排提示同步补齐。

## 0.1.85（2027-01-02）（Phase 7 WIN5：Windows 原子自升级、断电恢复、单次回退与干净卸载）

- Go Supervisor 开放 `generation_switch=true` 与维护态受控 `switch_generation` 动作，支持 `enter_maintenance(drain_child)`、维护期 `stop` 在提交收尾后生效及失败锁定 `recovery_required`；CLI 新增 `atlasfabric supervisor shutdown`（只读 `status` 不唤醒宿主）。
- 接入 U2/U3 升级执行器 Windows 适配层（`upgrade-win.cjs`）：放行 `win32-x64`、禁生 systemd unit、旧宿主能力不足维护前零停机拒切（AC-35b）、双代不可变目录零覆写占用 DLL、携 `transaction_id` 原子指针单次切换（AC-35c 断点①）、`committed` 后仅向前恢复且尊重维护期 `stop`（AC-35c 断点②）、提交前单次回退与损坏指针 `recovery_required` 保留两代。
- 修复 Windows 目录 `fsync`、无 shell `npm-cli.js` 调用、`upgrade_discovery.py` Windows 运行时映射与 `upgrade_submit.py` 包根解析；扩展 `product-windows.ps1 -Stage WIN5` 覆盖隔离双版升级、故障注入与干净卸载重装全流程。

## 0.1.84（2027-01-02）（Phase 7 WIN4：Windows 登录计划任务自启、原生系统托盘与 N4 企业代理对齐）

- 新增 `atlasfabric autostart enable|status|disable` 与 `af-supervisor.exe logon-start`：按 SID+root 幂等注册当前用户最低权限（`LeastPrivilege`）且禁超时（`PT0S`）的登录触发计划任务，基于 Win32 登录会话 LUID 分离「本会话主动停服」与「自启动开启」，同会话重试不覆盖 `stop`、新登录按授权拉起、`maintenance`/`failed`/`recovery_required` 优先阻断。
- 新增纯 Win32 `Shell_NotifyIconW` 原生系统托盘（`atlasfabric tray` / `atlasfabric tray quit`），经受保护宿主管道显示版本/状态/故障/代理来源，退出托盘不影响网关，无交互桌面自动优雅降级。
- 实测对齐 Phase 6 N4 企业代理（`environment` 缺变量 `blocked`、临时壳环境变量快照、`manual` 凭据 ACL 隔离、本机零代理、S1 导出与任务 XML 零凭据/SID/路径泄露）；扩展 `product-windows.ps1 -Stage WIN4` 覆盖 AC-34a–d 实机验收。

## 0.1.83（2027-01-02）（Phase 7 WIN3：Windows Go Native Supervisor、Job Object 守护与崩溃退避状态机）

- 新增零外部依赖 Go 1.26.11 Windows x64 原生宿主 `packages/product/supervisor/`（确定性交叉编译 `contrib/windows/af-supervisor.exe` 并锁定 `native-allowlist.json`），独立部署至 `<root>/supervisor/`，持有用户+根独占互斥体、`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` Job Object 与协议 v1 受保护命名管道（64 KiB 帧上限、SID/HMAC 校验、`request_id` 幂等与禁止任意路径）。
- 完整实现监督状态机（`1/2/4/8/16s` 崩溃退避、6 次入 `failed` 跨宿主重启持久化、连续 3 次健康异常进 `degraded` 不误杀、退避期 `stop` 零拉起、维护期零普通恢复、`reset` 禁清维护/救援态）与 5 MiB × 3 脱敏轮转日志。
- CLI 新增 `atlasfabric supervisor status|logs|reset`，Windows `start`/`status`/`stop`/`restart`/`doctor` 接入宿主管道并实现 WIN2 手动实例显式 `--handoff` 排空交接；扩展 `product-windows.ps1 -Stage WIN3` 覆盖 AC-33a–d 实机验收。

## 0.1.82（2027-01-02）（Phase 7 WIN2：Windows 安全进程句柄、ACL、受保护命名管道与手动启停/重启）

- 新增纯标准库 `ctypes` Windows 平台原语层（`win_platform.py`）：受限进程句柄身份探测（`pid`/`creation_time`/`sid`/`exe_path`，`ERROR_ACCESS_DENIED` 恒判 `unknown` 绝不误杀）、句柄复核受控清理、SID+root 操作系统命名互斥体、`D:P` 禁继承 ACL 加固与只读审计修复指引；全面清除 Windows 路径下的 `os.kill(pid, 0)` / `fcntl` / Unix 托盘伴侣，并启用 `SO_EXCLUSIVEADDRUSE` 保证端口冲突明确 `exit 3`。
- Gateway 新增同用户受保护本机命名管道控制面（`PIPE_REJECT_REMOTE_CLIENTS` + 用户 DACL + `ImpersonateNamedPipeClient` SID 校验 + 64 KiB 分配前截断 + 单次挑战 HMAC 防重放），支持 `status` / `drain` / `shutdown` 与网关优雅排空。
- 启动器开放 Windows `start`/`status`/`stop`/`restart`/`doctor`（显式回报 WIN2 手动模式，无崩溃自动拉起与托盘能力）并补齐全平台 `atlasfabric restart`（排空超时或归属不符保留原现场、禁止另起第二实例）；扩展 `product-windows.ps1 -Stage WIN2` 覆盖 AC-32a–d 实机验收。

## 0.1.81（2027-01-02）（Phase 7 WIN1：Windows x64 离线运行时打包、安全归档审计与隔离自检）

- 同一 npm `.tgz` 纳入 `win32-x64` 锁定版 CPython `3.11.18+20261026`（SHA-256 校验 + 构建期归档审计 + PE magic-byte 白名单门禁修正）；`lib.cjs` 与 `config.py` 开放 `win32+x64` 映射与默认数据根 `%LOCALAPPDATA%\AtlasFabric`。
- 实现纯 Node tar.gz 预审计（拒路径穿越/盘符/重解析点/保留设备名/大小写冲突）与单写者版本代原子提交（`runtime/versions/<version>-<digest>/` + `active.json`，含独立 Python/网关/控制台资产，移走 prefix 非 CLI 资产后仍独立完整）。
- 新增 `atlasfabric runtime prepare` / `atlasfabric runtime verify` 与原生验收脚本 `scripts/acceptance/product-windows.ps1`（WIN1 阶段对 Windows `start`/`stop`/`status` 明确门禁提示，待 WIN2 安全锁与命名管道适配后开放）。

## 0.1.80（2027-01-02）（修复场景切换/停止 P1 声明指纹漂移缺陷）

- `scene_ops.py` 将 `last_verified_preset_id` 迁至独立 `0600` `O_NOFOLLOW` 账本 `<root>/presets/verified.json`（不再于 `mgr.start()` 后回写 `engines.json`），`engine_presets.switch_engine_preset` 对已在跑引擎改为先以旧 `cur_spec` 停机释租再写盘拉起；彻底消除实机 `scene stop` / 跨模型 `scene switch` 触发 `409 pending_reclaim` 声明指纹不一致问题，并在单测中接入真实 `launch_txn.canonical_fingerprint` 强核验回归钉。

## 0.1.79（2027-01-02）（AtlasInfer 模式预设管理、场景一键启停与原子切换全量落地）

- 网关内置 `atlasinfer_presets.json`（Muse 4 档 + Qwen4 4 档共 8 档 `256K/512K/1M` 实测零 Swap 典配）、`engine_presets.py`（自定义模式 `custom:<model_id>/<name>` `0600` 存储与引用防删、三层 VRAM/RAM/SSD 零 Swap 规划、能力互斥校验、`/cache` 非嵌套与 `0600` `O_NOFOLLOW` `tuning.conf` 原子写）与 `engines.py` 防漂移容器标签（`af.preset_id`/`af.preset_fingerprint`）。
- 新增 `scene_ops.py` 场景一键启停与原子切换状态机（同模型切模式 / 跨模型独占热切换 / 失败自动回滚 / 同 GPU 单飞互斥 / 15 分钟 `request_id` 幂等 / `<root>/scene-jobs/` `0600` 异步账本），开放 `/admin/engines/presets*` 与 `/admin/engines/scenes/*` 全部原生契约端点并纳入 `af-native-api-contract.md` 双向守卫；启动器直通 `atlasfabric preset`（含 `save`/`delete`）与 `atlasfabric scene <list|status|start|stop|switch|job>`。
- 控制台 `#/local` 顶部新增 `SceneSwitcherBar`（宿主硬件态势条、当前在线场景 + `[一键停止]`、分模型内置/自定义模式胶囊与保存删除抽屉、含实时零 Swap 预算与自动回滚的切换确认框、1.5s 轮询内联阶段进度条），并同步保留 `AtlasInferScenarioSwitcher` 与 `AtlasInferPresetImportCard`，配套全量网关测、启动器测、Vitest 与 8 矩阵 Playwright E2E。

## 0.1.78（2027-01-01）（Phase 6 N4：企业代理管理面、CLI 只读诊断、S1 导出脱敏与控制台配置卡）

- 新增 `network_handlers.py` 与原生受保护管理端点 `GET/PUT /admin/network`（CAS 409 冲突保护、`keep`/`replace`/`clear` 凭据显式轮换、拒绝掩码覆盖、受控 PEM CA 上传、独立 `*` 绕行显式确认）、零网络 `POST /admin/network/preview` 与确认门限流 `POST /admin/network/test`（零模型生成），并同步登载至 `af-native-api-contract.md` 与 `test_af_native_contract.py`。
- `config_diff.py` S1 `redacted_export` 新增脱敏 `network` 段；启动器透传 `--proxy-mode`，`atlasfabric doctor` 新增只读 `network` 诊断（严格分离当前 shell 环境、已保存配置与运行实例快照，无凭据泄漏）。
- 控制台设置页新增 `NetworkProxyCard`（`api/network.ts`），配套单测（`NetworkProxyCard.test.tsx`）、网关集成测（`tests/test_network_admin_n4.py`）与 AC-30c 8 矩阵 Playwright E2E（`e2e/network-proxy.spec.ts`），收口 Phase 6 N1–N4。

## 0.1.77（2027-01-01）（Phase 6 N3：供应商独立代理覆盖、全辅助出口迁移与精准故障归属）

- 开放按供应商独立 `proxy_mode` 覆盖（`inherit`/`direct`/`environment`/`manual`），单次池请求锁定同一网络配置代并按候选重算出口；`proxy.py` 新增 `request_with_egress` 与基于 `httpcore` 公开 `trace` 扩展的结构化阶段归属（`proxy_connect`/`proxy_auth`/`proxy_denied`/`proxy_handshake`/`target_tls`/`upstream`/`ambiguous`/`stream_broken`）。
- 落实同请求共享代理故障作用域（AC-29a）：proxy 级故障跳过同代理后续候选、不污染模型冷却，零模型发送时转试独立出口；target 级拒连（403/`target_tls`）不影响同代理其他目标；明文正向代理 502/503/504 归 `ambiguous` 绝不重放、C1 计量标 `uncertain`。
- `cloud.probe`、`cloud/discover`、`oauth`、`quota` 全量迁至统一出口传输；池实发回环自调用与本地引擎 `sleep` 显式禁代理禁重定向；R3 摘要与 `requestlog.py` 白名单同步接入脱敏出口归属字段与 C1 计量去重；新增 `tests/test_proxy_egress_n3.py` 覆盖 AC-29a–e。

## 0.1.76（2027-01-01）（Phase 6 N2：HTTP/HTTPS CONNECT 代理传输、全局租约池与未迁辅助保护）

- `proxy.py` 新增 `_UpstreamTransport` 双模工厂（直连 `ConnectionPool` / 代理 `HTTPProxy`）、`ClientLease` 与进程级 `EgressClientRegistry`（全局并发预算共享、脱敏哈希池键、切代排空、`server_close` 清理）、逐跳头与代理认证隔离、企业 CA 目标上下文加载、脱敏代理错误分类与跨线程 keepalive 看门狗防误杀重绑。
- `server.py`、`pools_http.py` 接入全局代理传输（直路/池路 HTTP 正向 + HTTPS CONNECT + SSE 生效，代理失败绝不静默降级直连、不污染模型冷却）；`cloud_handlers.py` 与 `quota.py` 对未迁辅助远端入口（`discover`/`probe`/`oauth`/`quota`）及供应商独立覆盖落实 N2 最低保护（AC-28e，零直连）。
- 新增 `tests/test_proxy_egress_n2.py` 覆盖真实 HTTP 正向 / HTTPS CONNECT / OpenSSL 企业 CA / SSE / 预算排空 / 跨线程 keepalive 看门狗防误杀 / 全网关集成（AC-28a–f）。

## 0.1.75（2027-01-01）（Phase 6 N1：企业代理配置校验、纯出口决策与未支持策略保护）

- 新增 `network_config.py`（`<root>/network.json` schema v1 严格校验、PEM CA 路径校验、单端点凭据绑定约束与 CAS 原子写原语）与 `egress_policy.py`（启动环境快照、零 DNS/零网络五步决策引擎及内部只读诊断摘要，明确标注 N1 仅策略决策）。
- 新增 `--proxy-mode` 启动参数与直路/池路 N1 外发保护（AC-27i）：提前写入非默认代理策略或损坏配置时阻止受影响外发（零直连、零代理、不污染模型冷却），同时保持回环管理与修复面可用；缺配置默认直连零回归。
- 新增 `tests/test_egress_policy.py` 覆盖 AC-27a–i 全量真值表与集成防线。

## 0.1.74（2027-01-01）（本地推理 P4：只读 9 字段 RSI 诊断、原生契约守护与 Hint 定型）

- 新增只读叶模块 `rsi_diagnostics.py` 与受回环保护端点 `GET /admin/diagnostics/rsi/<id>`（`Cache-Control: no-store`）：严格 9 字段白名单、拒重定向、≤2s 超时、≤256 KiB 上限、基于 `atlasinfer:0.2.26-sm120a` 实机字段映射，零配置写、零路由健康账本写。
- 原生契约文档 `af-native-api-contract.md` 与 `test_af_native_contract.py` 双向锁定 `/admin/diagnostics/rsi/<id>` 及 9 字段白名单；`test_p4_rsi_diagnostics.py` 覆盖全负例矩阵（失联/重定向/超限/超时/过期代/错实例/结构失配）与 K12 架构分层边界。
- 控制台 `LocalWorkbench` 条件渲染只读 RSI 面板：仅 `managed_adapter === "atlasinfer"` 实例可见，Mac 工作台无符合条件实例时完全隐藏且零请求（L04）。
- 完成 Hint 架构第 4 步正式保留裁决（`keep`）。

## 0.1.73（2026-12-31）（本地推理 P3：三入口统一受管资格、任务防串与零出站保障）

- 新增 `engines.is_managed_spec` 与 `EngineManager.managed_eligibility` 单一真值函数，统一直连裸名、`local/<alias>`、路由池（预览/状态/实发）及 `/admin/routing/explain` 的受管就绪判据（租约/代际准入 + 同代同实例 `model_evidence=="matched"` + 任务分类）。
- 落实受管本地零出站保证（K07/K08）：受管裸别名未就绪/失配/换代过期时锁定回落本地受管错误，绝不漂移至同名远端；`local-only` 池零出站，跨位置池按策略回退；存量非受管引擎兼容不变。
- 落实任务分类防串（K09）：`embedding` / `rerank` 引擎在直连、显式寻址与池三入口均以 `task_mismatch` 拦阻且零转发。
- 落实别名碰撞登记门禁（K11）：`PUT /admin/engines` 与受管 `POST /admin/packs/install` 遇现有池名或启用远程/云模型裸名冲突一律 `409 alias_conflict` 零写盘。

## 0.1.72（2026-12-31）（本地推理 P2：双端真实受管引擎、无明文令牌与模型级就绪）

- 新增 `readiness.py`：有界无重定向 `/v1/models` served-name 三态证据（`matched`/`mismatch`/`unverifiable`）、非符号链接+SHA256 资产校验、Mac `llama-server -lv 4` Metal 层卸载核验与 AtlasInfer `0600` 配置文件无明文管理令牌管理。
- Mac（R4c-c / M01–M03）：新增 `llm.llama-cpp-metal` 正式条目；支持 `darwin-unified-memory` 受管发射预算闸、跨根租约互斥与 `footprint` + `pgid` 独立释放核验（Apple M3 Pro + `llama-server b12361` 真机全过）。
- Linux（L01–L02）：新增 `llm.atlasinfer` 受管条目，落实非 root 只读容器、`--cap-drop=ALL`、回环双口、零 `-e` 令牌文件注入与管理口降级隔离，并支持显式可审计的工作站桌面 GUI 占用策略（RTX 5090 D + `atlasinfer:0.2.26-sm120a` 真机全过）。
- 控制台本地工作台只读展示模型就绪、管理口状态与 Metal 卸载层数徽章。

## 0.1.71（2026-12-31）（Linux 真机 P0 双缺陷修复与双协议本地引擎原生直通）

- 修复 Linux 实机受管 GPU 启动与退场两项 P0 缺陷：`nvidia-smi --query-compute-apps` 字段由 `pid,uuid` 改为 `pid,gpu_uuid`；真实 Docker 容器停止后 `NetworkSettings.Ports` 清空时，`inspect_payload_verdict(..., require_running=False)` 回查 `HostConfig.PortBindings` 严格核验端口映射，不再误判 `pending_reclaim`（已于 RTX 5090 D + Docker 29.1.3 真机完成 L03 五场景全过验证）。
- 本地引擎声明支持可选 `openai_native: bool`：与 `anthropic_native: true` 同时启用时，直连与池路由对 `/v1/chat/completions` 与 `/v1/messages` 均原生直通，避免双协议引擎（如 AtlasInfer / `llama-server`）被不必要桥接；缺省完全兼容既有行为。新增无密钥零鉴权头及防伪造 `X-Atlas-Rsi-Probe` / `X-Atlas-Admin-Token` 头透传回归测试。

## 0.1.70（2026-12-31）（本地推理首期：Linux 优先）

- 增强受管实例身份、宿主租约和生命周期回收核验；已完成双端通用制品与同 tar 层 SHA256 对拍发布。Mac 统一内存受管专项移至后续版本，既有路径保留。

## 0.1.69（2026-12-27）（Hint 首期：路由本地未就绪解释）

- 路由池 dry-run 对 `local_not_ready` 候选投影可选 `decisions[].hint`（rule_id=routing.local_not_ready，severity=warning；subject 绑定候选与池，证据取本次预览时点与池修订；动作白名单仅 open_local_inference）。字段超限或体积超 4096 字节整条省略，原决策照常返回；零副作用不变。控制台候选行显示影响与可展开依据，白名单动作跳 #/local，未知动作纯文本，无效数据降级。PR 报告新增 hint-report 证据投影（断言独立，建议性）。

## 0.1.68（2026-12-26）（路由池界面对齐）

- 路由池组沿用云端接入的目录与详情布局。选择池后只展示该池的候选与操作，批量勾选独立于详情选择。

## 0.1.67（2026-12-26）（用量观测改版）

- 控制台新增用量概况，分区展示池与模型用量、最近请求、成本与云端余量。支持从失败数直接打开排查，窄屏将记录转为带标签的布局。
- 六工作台统一界面层级。导航采用 AtlasFabric 标识与 @AtlasWork 署名。总览可从异常定位路由池，路由池新增目录与候选健康筛选。本地、云端与设置按操作任务分区。

## 0.1.66（2026-12-26）（S3 应用与恢复）

### 新增
- **导入应用/恢复/状态端点（`POST /admin/config/import/apply|restore`、
  `GET /admin/config/import/status`，#242）**：预览消费式应用（幂等回执/
  维护与快照门禁/写后核对）、`<id>.before.json` 固定恢复点（0600）、恢复
  前编辑 409 零写、断线 status 核验、损坏记录 `job_corrupt` fail-safe。
- 控制台导入向导应用链：request_id 发前持久化、status 核验找回（真实计数）、
  写后过期 selections 清空（无假警报）。

## 0.1.65（2026-12-26）（S2 差异预览）

### 新增
- **导入预览端点（`POST /admin/config/import/preview`，#239）**：
  - 受保护零写：服务端原始校验先行（重复对象键拒/`fabric-` 保留前缀拒/
    bool 冒充 type 级拒/413 按解析后 UTF-8 字节），锁内读基线+分组+标识；
    409 仅 corrupted/external_unversioned（unknown=正常态）；基线漂移返
    200 新代（409 留给 S3 apply 锁内重验）。
  - 五组静态归属：added/identical/conflict/blocked/local_only（仅比
    id/kind/models）；行级可行性与悬空依赖阻断（pools 启用候选 `model`
    引用被删模型→禁替换并列引用清单）。
  - 本地补全：新增/改名合成完整候选（source=user/enabled=false/双 ingress
    =false/无凭据）过 `_validate_profiles`+合并图命名空间互斥；显式替换
    只变 models 且内存权威保留本机真实 credential_ref（UI 投影层不回显）。
  - 预览标识：15 分钟 TTL 内存表（惰性清理/容量 256/monotonic），绑定完整
    四域基线+完整变更集——S3 apply 仅凭标识取用，禁信前端回传。
  - AC-25a 幂等：rename_to 本机已存在同内容（非 builtin）→
    `skipped_identical` 不入变更集，全跳过=无差异禁提交。
- **导入向导（Settings 高级区）**：文件选择→客户端预检（S1 校验器复用，
  失败不触网）→五组处置渲染→逐条选择（递增 seq 序号闸丢弃迟到响应；
  空 rename_to 不派发预览）→对账四元组确认行（file_meta SHA256 与标识
  绑定同源+来源勾认）；失效三语义（换文件重置自动重预览/revision 漂移
  轮询/15 分钟过期）；离开经 dirtyForm 守卫；全程零写零上游请求。

### 兼容
- console vitest 513、tsc/lint 净、e2e 288/288（含导入五链 40 例：零写取证
  =除 preview 自身 POST 外非 GET=0）；网关 preview 30 例+契约 4 例、全量
  pytest 1935 无回归；两端评审（整体层方案 v1.2 六钉+实现票 R1-R4 修复轮
  +放行；Mac 交接面 J4-J7+终头票，均同意合入）。
- S3（应用与恢复）后置：提交按钮=differs+来源勾认门，本版仅预览与选择。

## 0.1.64（2026-12-26）（S1 profile 导出）

### 新增
- **Profiles 导出卡（Settings 高级折叠区，#236）**：
  - 导出文件形 `atlasfabric_profile_export` v1：五顶层键（atlasfabric_profile_export=
    1/schema_version/source_version/exported_at/profiles），profile 条目码元排序；
    `source_version` 记导出源实例版本（phase-5 原名回齐）。
  - 单读快照同源：挂载即一次 GET /admin/profiles，导出零二次 fetch（e2e 页级
    零写取证=全局非 GET 请求计数为 0）；勾选→模型清单+排除说明固定文案
    （排除键不回显值）。
  - 限值硬校验：TextEncoder UTF-8 字节计（非字符串长度）1 MiB 上限+500 条目
    上限，超限 role=alert 且不派发下载；对象 URL 用后延时回收。
  - 排除键：credential_ref/ingress/enabled/source/note/default_route 及地址形
    键不入导出（脱敏域与 phase-5 设计一致）。
  - 导入校验器严格拒分向（S3 应用侧共用）：组装器对不识别 kind 跳过并记
    excluded，校验器对非法文件严格拒——五顶层键白名单/ID 规则+重复 ID 大小写
    折叠/条目级白名单/models 非空+同条目重复拒+fabric- 保留前缀拒/空集拒/
    `atlasfabric_export` 旧名互斥；同名模型同条目 models 数组合法（D4）。
- **pools e2e 结构修复（S1 实测显形）**：种子单写者化（种子 PUT 归 light-desktop，
  他项目只读轮询 ≤25s）+写链移专属写池 `fabric-edit`（池名必须 fabric- 起头+
  enabled 必填两网关约定实证记入注释；fabric-web 全程所有项目只读——写用例与
  他项目断言零竞态）+F03 在专属池上 editSaveOnce（超时先 reload 查目标序——
  cand-down 非幂等防多移一位）+F03a 原严格序断言一字不改复原。

### 兼容
- gateway 零改动（导出走既有只读端点）；console vitest 496、tsc/lint 净、
  e2e 248/248（冷空 root 两轮复跑实证）；两端评审（整体层方案 v1.1 六钉+
  实现票 M1-M4+终核通过；Mac 交接面终审+终头票+新 head 双快核放行，均同意合入）。
- D7 跨机配置可移植裁决落台账：同步方式=手动文件交换；部署事实单向 Mac→Linux；
  收窄边界三条款（真实跨机验收单向/合成双向注入用例保留/phase-5 表述注记收窄）。

## 0.1.63（2026-12-25）（W3 配置与操作）

### 新增
- **五态独立反馈（保存/生效/失败/冲突/恢复，#233）**：
  - useSaveGuard 共享件：模块级注册表同步锁（九键锁表=对象×操作互斥，双击恰一次
    写）+待核验四分类读回（已应用/未变化/其他更改/无法确认；触发=网络失败/5xx/
    显式超时）+断线恢复禁止自动重放（重提必须用户手动）。
  - Local：期望配置与进程实况双卡（生效徽章按 ownership/spec_match 口径——运行态
    无实例 revision 不冒充已生效）+「重新查询」+确认行（D1 换引擎重出）。
  - Cloud：凭据仅显示设置状态不冒充已验证+确认行；probe 与保存互斥（双键持有）。
  - Settings：升级 confirm() D1 三校验（重拉 plan 比 plan_id/target.sha256+目标
    一致+expires_at 过期作废重拉）+生效核对行（0.1.44 六态机既有）。
- **脏表单三径守卫**：Shell displayedRoute 与地址解耦（active/标题/aria-current/
  Workbench 全量派生）+nav 与站内深链写前拦截（取消=零地址操作）+浏览器 Back/
  Forward 按 navIdx 差 history.go 撤销（零历史栈污染）+dirty-only beforeunload；
  HashRouter patch/useFaceQuery 清理透传 history.state（afEntry 不再被筛选擦除）。
- **冲突处置三动作**：409 保留非敏感草稿+清秘密输入（Cloud 改现行保留 key 行为）+
  重锚/弃稿/展差异（均不自动重发，重提手动）。

### 兼容
- gateway 零改动（D2）；console vitest 476、tsc/lint 净、e2e 240/240×8 稳定（含
  断线三段写计数/注桩冲突链/守卫三径/双击恰一次写）；两端评审（整体层 v1.1 八钉
  +实现票两轮+终核通过；Mac 交接面 v1.1 终审+终头票，均同意合入）。

## 0.1.62（2026-12-25）（W2 观测与诊断续件+收口补件）

### 新增
- **W2 续件五项（#230，SDD T-22 续）**：
  - O1 迟到覆盖不变量**行为钉**：慢 window=day 响应在用户切回 24h 后 resolve，
    视图仍显 24h 数据（keyed query 结构行为级取证；resolveDay 守门前移防场景空转）。
  - 回返焦点兜底：回返后原行消失时聚焦列表标题锚（离屏 h3，去 aria-hidden
    ——焦点落点对读屏可宣告）。
  - SourceBadge 消费落位：at 取**响应体时间戳**（pool=observed_at/usage=to_ts/
    costs=as_of/requests=attempt ts）。
  - refetch 保形：滚动位置与展开队列跨 5s 轮询保留（真浏览器断言；规格勘误：
    池队列折叠态=持久偏好带重载记忆，:42 reload 边界只约束历史项选择态）。
- **W2 收口补件（两席票文 pins）**：
  - StatusWorkbench 下钻入口本体：健康卡裸链 `#/pools` 收编
    `#/pools?health=cooling`（白名单筛选键直达）；异常事件卡（/api/anomalies
    近 5 条）category model/routing→`#/usage?outcome=failed`，其余域显式
    「（X 域无下钻）」不产死链，id 不入 URL。
  - AC-22 全路径 e2e：异常卡点击→URL 带筛选键→列表只显示筛后行→清除筛选
    （replaceState 移除键+history.length 不增长）→未知 outcome 值白名单清理
    不白屏（anomalies/requests 按需注桩余走真服，8 project 矩阵）。

### 修复
- refetch 保形 e2e flake 根治：body minHeight 注桩解耦页面天然高度（桌面视口
  +网关无冷却态时 y=0 数据态前置）+ `overflow-anchor:none` 关闭 Chrome 对
  重渲染 ±4px 的滚动代偿（数值等式断言保持锐利）。
- Mac 终审三互补 Minor：O1 waitFor 守门前移/焦点锚去 aria-hidden/refetch e2e
  waitForResponse 取代定长 6s 等待。

### 兼容
- gateway 零改动（D2）；console vitest 450、tsc/lint 净、e2e 192/192×8 稳定；
  两端评审（整体层续件复核票+补件票+终头增量确认；Mac 交接面终审票+三 Minor+
  终头票，均同意合入）。W2 收束随本版发布回执落账。

## 0.1.61（2026-12-25）（W2 观测与诊断首件）

### 新增
- **W2 观测与诊断首件（#227，SDD T-22/FR-22/AC-22 部分；AC-22 全路径 e2e 走查与下钻入口归续件）**：
  - UsageWorkbench outcome 筛选（实际尝试区）：face 白名单 `outcome=all|failed`
    （:41 首批示例值域，failed=既有 error 列/status>=400/池摘要 failed——不引入
    新值域）；消费既有 /api/requests 读面，gateway 零改动（D2）；
    「清除筛选（本页）」钮（patch undefined 移除键，replaceState 纪律）。
  - entryState 按历史项内存态：entry 身份存 history.state（goBack 存续）、
    载荷存内存 Map（reload 清空=重载只恢复白名单筛选不恢复选中行/展开）——
    goBack 保选中行 / reload 不恢复 两例分测（AC-22 与 :42 各自钉住）。
  - useFaceQuery 重复键差一钉：`?k=a&k=b` 回默认并清理地址（:41「重复键回到
    默认值并清理」）。
  - SourceBadge 数据来源三源徽章：live=实时快照（未测=待探测不冒充已测）、
    history=历史记录（attempt ts）、estimate=**估算（按当前价目）**（读时重算
    非历史事实，D5 建议形纪律）。
  - DryRunPreview 零增量证据钉：连续 3 次预览请求清单零推理路径（AC-22 增量=0）。

### 移除
- **sequenceGate 序号闸清退（O2 版本史留痕）**：0.1.60 曾列交付面，W2-3 裁决
  清退（无消费方死代码；迟到写隔离由 keyed query 结构天然承担——迟到响应写
  非活跃键缓存不覆盖新窗口视图；W1-M1 终态=清退非消费，台账入账）。

### 兼容
- gateway 零改动（D2）；console vitest 446、tsc/lint 净；两端评审（整体层
  同意开工+首件通过；Mac 交接面前审+终审同意合入）。

## 0.1.60（2026-12-25）（W1 shell 导航与公共状态）

### 新增
- **W1 六工作台 shell（#223/#224，SDD docs/sdd/2026-12-20-upgrade-and-routing
  T-21/FR-21/AC-21；D6 用户裁决=保留六工作台+深链）**：
  - HashRouter 参数化：path/params 拆分（带参深链 `#/usage?window=day`
    直达/刷新保参/前进后退保参）；useHashRoute 二元返回与既有调用方零改动；
    navigate 同路由保留 query（防误清）、跨路由裸 hash（query 按 face 作用域）。
  - useHashQuery/useFaceQuery 独立筛选读写：face 白名单（写侧越界拒写、
    读侧未知键/非法值静默回默认并**清理地址**）、patch 走 replaceState
    （筛选不刷爆后退栈）+ 同步 setState；URL 筛选首批=usage `window`
    （24h|day|month 主用量窗维）/`cost_window`（24h|7d|30d 成本滚动窗维，
    两族分名）+ pools `health`（all|available|cooling）；密码/查询原文/
    草稿禁入 URL。
  - AsyncSection 公共数据视图六态（首次载入/空/刷新中/旧数据/无权限/失败）：
    刷新失败保留最近成功时间；staleness 唯一判定源=块2 config_version 令牌
    （经入参消费，禁第二套过期判定）；no-permission 消费 restricted_sections。
  - sequenceGate 序号闸（phase-4 页面状态契约：只有当前序号可更新页面，
    含错误与 finally）；theme.css 语义刻度（间距/排版/状态色/聚焦环，全绑定
    ui-kit 令牌零新字面量）；Drawer 焦点恢复修复（条件卸载形态恢复移入
    effect cleanup——Esc 关闭焦点回触发钮，AC-21 键盘可达）。
  - AC-21 参数化深链走查：带参直达/刷新保参/前进后退保参/成本维独立
    × 8 project（4 视口×双主题）= 80 passed。
- 两端评审：整体层同意开工+收口通过（W1-1~W1-4 钉全收）；Mac 交接面同意
  实施+两件终审通过（N1 face hook/N2 spec 修订/n1 aria/续件钉全落）。

### 兼容
- **gateway 零改动**（D2 判定：纯控制台面）——旧版深链 `#/zone` 行为不变；
  新增参数段对旧书签无影响（无参数=缺省筛选）；console vitest 440、
  tsc/lint 净、e2e zones 80/80。

## 0.1.59（2026-12-23）（C3 预算）

### 新增
- **C3 预算与核对（#218，SDD docs/sdd/2026-12-20-upgrade-and-routing
  T-20/FR-20/AC-20）**：
  - `config/budgets.json` 金额阈值域：CAS 全量替换（可变现行配置——阈值
    变更即时生效下次聚合）；条目 (provider,currency,window) 唯一，
    threshold 字符串形 Decimal 有限非负（=0 恒 reached）、窗口白名单
    {24h,7d,30d}、币种 ISO 大写三字母、"*" 通配显式拒；
    `display_enabled` 默认 false（仅控制台金额展示开关，token 预警不受
    影响）；**提示不参与选路**（D5 裁决）。
  - GET/PUT /admin/costs/budgets（PUT=_guard_local CAS；400 invalid_config
    / 409 返回当前代；threshold 唯一管理读门）。
  - GET /api/metrics/costs 窗口成本聚合（读时直和，金额不落库）：四态
    status（reached≥阈值/incomplete<阈值且有未知项/unset 无阈值/ok<阈值
    且证据完整）；分原因计数两级口径（组级=币种平行视图；顶层=尝试级
    唯一分类禁叠加）；供应方级证据缺口传播（未定价笔归属币种不可知，
    附着供应方全部币种组）；legacy_unattributed_requests（旧行不归属不
    推算）；coverage_incomplete（日志覆盖语义）+ metering_failures_total；
    窗口独立枚举未知值 400（显式预算语义不静默回退）；as_of 显式可选
    （分页/汇总共用同一截止时点）；受限态=providers 面先例（窗口级骨架
    +restricted_sections:["by_currency"]，组身份/金额/status/threshold
    整组进凭据门）；聚合不携带账号/密钥/原始请求/错误文本。
  - UsageWorkbench「成本核对」卡（独立滚动窗 {24h,7d,30d} 与顶部自然窗
    段分离）：display_enabled=false 只显未开启提示；受限态钥匙引导；
    分币种表（金额字符串直显/四态徽章/分原因计数）+ 覆盖注脚。预算
    编辑面仍 CLI/API（W 块前限制同 C2-1）。
- 两端评审：整体层通过（2 Minor 本 PR 收：顶层计数尝试级唯一分类 C3-F +
  coverage 语义收窄 C3-G）；Mac 交接面同意合入（Important T20-X2 路线 a
  收口，双席对齐注记 2→1 断言口径）。

### 兼容
- **零 schema 变更**（D2 判定）：预算在配置面、聚合读时派生不落库——
  旧版忽略 budgets.json，budget_warning token 口径原样（AC-20）；回退
  保留 budgets.json 与聚合面语义。T19-X1「按原因统计笔数」随本版聚合面
  交付（顶层尝试级唯一口径）。

## 0.1.58（2026-12-23）（C2 价目）

### 新增
- **C2 价目版本化与读时估值（#215，SDD docs/sdd/2026-12-20-upgrade-and-routing
  T-19/FR-19/AC-19）**：
  - `config/prices.json` 版本化价目：CAS 全量替换（单文件 CAS，与 bindings
    同则）；区间键=provider/model/币种 × `effective_from`，左闭右开——显式
    闭合区间穿插重叠拒绝（to=from 相邻允许）、开放末端（to=null）允许更晚
    起点接续（估值按 from 最晚命中消解）；**已写入区间（键+起点）值不可变**
    （幂等携带一致值允许，改值 400；整键删除=该键历史估值退化缺价）——修正
    以新增更正区间表达（D5 裁决）。校验 fail-closed：价列限字符串形 Decimal
    有限非负（NaN/Infinity/负数/JSON 数值全拒）、币种 ISO 大写三字母、
    时间戳 UTC 规范形 `…Z`、批内 (键,起点) 重复拒。
  - `pricing.value_event` 读时估值纯函数：三价公式 (输入−read−creation)×
    普通价 + read×读价 + creation×写价 + 输出×输出价 /1e6（写价≠读价，
    C1-1 衔接）；缺价只阻断非零分量（0×任何价=0），非零缺价 → 整笔空 +
    missing=<价列名>（不做部分估算）；无区间匹配 → missing="input"；
    `usage_unknown:<C1 原因>` 直通；已知零估 "0"；`clamped` 布尔标注普通
    分量钳 0 的上游报数异常（显式可见）；Decimal 字符串形全程，展示层才舍入。
  - 读出端：GET /admin/prices（no-store）+ PUT /admin/prices（_guard_local
    CAS 全量替换，400 invalid_config / 409 revision_conflict）；
    GET /api/requests/<id> 明细态附 `cost.attempts[]`——逐计量行 × 价目在册
    币种各自成行（按币种独立核对，事件币种取价目权威），受限态不带，C1 前
    旧行空表不虚构。金额不落库（读时派生，改价后历史事件按区间语义复查）。
- 两端评审：整体层同意（无 Important，2 nit 吸收=clamped 显式可见 +
  price_version 语义澄清）+ Mac 交接面同意合入（三钉逐项对码全落实）。

### 兼容
- **零 schema 变更**（D2 判定）：价目在配置面不入库、估值读时派生不落金额
  列——旧版忽略 prices.json 记账面照旧，不关版本对自动切换；回退保留价目、
  计量事件与版本引用。控制台编辑面在 W 块（本版价目维护经 CLI/API）；
  T19-X1（FR-19 逐原因笔数统计聚合面）随 C3 /api/metrics/costs 交付。

## 0.1.57（2026-12-23）（C1 计量）

### 新增
- **C1 用量归属（#212，SDD docs/sdd/2026-12-20-upgrade-and-routing T-18/FR-18/AC-18）**：
  - `request_attempts` 计量明细表（schema v8）：每次真实发送一条计量事件——以
    request_id+ordinal 幂等去重（UNIQUE+INSERT OR IGNORE；幂等=同投影重放，
    迁移回填/写重试不叠加；跨行不合并）；候选跳过不计费；失败尝试保留上游
    报告用量；流中断/旧行缺证据=unknown（tokens NULL+固定码），明确零=已知零；
    摘要截断行 truncated=1（覆盖不全标注）。存量行不回填（无明细=未知）。
  - 缓存分列不压扁（评审 C1-1）：Anthropic cache_creation（写价）与
    cache_read（读价）分列——obs.parse_usage_detail/usage_cache_split/SSE
    scanner result_detail；tokens_in 跨协议恒为总输入（含两缓存分量）。
  - 直连行 token 证据在场才投影 ordinal=1（未实发的 401/no_route 不冒认
    计量事件）；计量写入=主记录后独立 try+失败计数器（明细失败不回丢
    requests 行，fail-visible）；forget 行+明细同事务清理。
- 两端评审：整体层有保留同意（8 项全采纳）+ Mac 交接面同意实施（两钉全吸收）；
  R3 双端验收 31/31 PASS；D5 成本边界=版本化价目+预算提示（用户裁决 #211）。

### 兼容
- schema v8：新增 request_attempts 表（CREATE IF NOT EXISTS，存量库迁移推进
  user_version；requests 表零列变更）——旧版对未知表天然可忽略，不关版本对
  自动切换；metering 读面经后续 C3 /api/metrics/costs 聚合暴露。

## 0.1.56（2026-12-23）（R3 路由解释与协议兼容）

### 新增
- **R3 历史轨迹（#208，SDD docs/sdd/2026-12-20-upgrade-and-routing T-15）**：
  - pool_summary v1 附加键（无库 schema 变更，旧行缺键=历史未记录，读面不
    补算）：candidate_order（选择代候选全序 attempted/blocked/skipped+固定码
    reason）、retry_wait_ms、total_elapsed_ms、truncated/attempts_total（轨迹
    上限 64 保首序）、逐跳 wait_ms（同目标重试前实际等待）与 switch（切换
    原因固定码十值，按当时动作表分支落码）。
  - 请求关联号：行 id 入列并回戳摘要 request_id（同事务）；新增
    GET /api/requests/<id> 单行详情（受限态行骨架降级与列表同构，两态
    no-store）；metrics-dictionary.md 契约登载。
  - dry-run 预览标注 previewed_at + config_revision（零副作用语义不变）。
  - 控制台：UsageWorkbench 轨迹展开全量渲染（当前池代次对照、差异显「配置
    已变化」、旧记录「历史未记录」禁补算）+ PoolsWorkbench DryRunPreview
    （预览于/代次/候选排序排除理由人话）。
- **R3 协议与鉴权（Issue #21 复核）**：本地双面模拟上游 18 格矩阵（直发/池 ×
  x-api-key/Bearer × 原生/桥接 × 流式/普通）——原生面按 anthropic_auth
  （缺省 x-api-key/bearer）+ anthropic-version 恒发；桥按目标协议恒 Bearer
  （anthropic_auth 不泄漏进桥面）；401 错误映射按入站协议+凭据零回显；未支
  持组合明确拒绝。复现结论：Q03 契约①实现完整，修复范围=0。
- **R3 隐私与兼容**：配置面字符串写/读双层长度钳制（120）；受限门覆盖新详情
  端点；控制台全字段可选兼容旧网关。

### 兼容
- 无库 schema 变更（pool_summary JSON 附加键 + rowid 读出）；旧记录缺新键 =
  历史未记录，不补算；/api/requests 行新增 id 字段（关联号，受限面同样可见）。

## 0.1.55（2026-12-23）（R2 并发验证）

### 新增
- **R2 并发演练与特征钉（#205，SDD docs/sdd/2026-12-20-upgrade-and-routing T-12/13/14）**：
  并发演练 10 例（屏障含主线程同时放行）——同键到期越点并发 claim_probe 恰一
  胜者、不同键独立准入、双键部分占用失败释放先前名额（受阻/成功/失败/超时/
  抛错逐项）、迟到成功不清除新冷却（代次保护）、正常成功恢复后重叠请求同时
  准入、失败回写重新冷却、空闲推进多周期零探测调用；故障矩阵与流式提交边界
  审计确认既有特征钉覆盖全表（429 五边界/5xx 同目标一次重试/401/404/熔断
  阶梯/半开/committed 永不重放/中断原因族）；GET /admin/pools/status 的
  health.summary 增 earliest_recovery_ms——全部候选被排除时的可知最早机会
  （无冷却→null，不虚构恢复时间）。

## 0.1.54（2026-12-22）（R1 统一健康证据）

### 新增
- **R1 健康证据与零副作用投影（#202，SDD docs/sdd/2026-12-20-upgrade-and-routing T-10/T-11）**：
  CooldownStore 证据记账（note_success/note_failure 既有写入点顺带记——零新写口，
  不引入第二份准入状态表）+ evidence_snapshot() 只读快照（过期条目如实保留——
  半开「可试探」与「从未冷却」可分辨；remaining_ms 单调推导）；pool_health 统一
  投影——状态优先级表（已停用>冷却>可试探>异常>健康>未知）、scope 隔离域
  （endpoint 端点键连坐 / target 404 仅该物理模型）、多重冷却全部解除才可试探
  （scope 展示剩余更长键）、OAuth 账号域证据按 provider 聚合附注（不改写候选
  状态——准入仍由 select_pool 决定）；GET /admin/pools/status 附加 health 投影
  （同锁同代同观察时点；池级 summary 可选 X/Y+排除原因；附加字段旧客户端兼容）；
  控制台池行健康条（状态文字+色彩双通道、冷却倒计时归零取新快照、旧服务
  「暂无健康数据」/读取失败降级语、旧快照标观察时间）+ StatusWorkbench 异常
  入口（冷却/异常候选池深链 #/pools）。

## 0.1.53（2026-12-22）（U3 客户端复核 D3）

### 新增
- **U3 客户端复核（#199，SDD docs/sdd/2026-12-20-upgrade-and-routing T-09）**：
  网关授权账本（POST /admin/upgrade/verify——real 即消费位：O_EXCL 先落盘
  后请求，二次 409 且结果未知明示「待复核，禁止自动补发」；synthetic 不占
  授权位；outcome 回写一经写入不可覆盖——迟到结果不改写待复核判定；
  GET /admin/upgrade/verify/<id> 状态读面）；CLI `upgrade verify`——默认
  合成三检（healthz + /api/status 版本对 + pools dry-run 零副作用选择）
  构造性零外部模型调用，--real 经授权面后对本实例发无工具、max_tokens=1
  短请求，429/超时/形态不符单列待复核 exit 3 不回退不补发，stdout 纯 JSON
  诊断走 stderr；控制台 VerifyPanel——升级成功态合成验证自动运行（零外部
  调用展示）、real 显式勾选+费用提示+密钥仅内存会话、待复核态隐藏授权入口。
- **安全复审三轮收口**：①对端认证——launcher.json × gateway.lock 双源核验
  + HMAC 实例挑战（GET /admin/instance/proof：nonce 签名=锁 token，端口
  复用冒充者凭据零出站）②密钥通道 env ATLASFABRIC_VERIFY_KEY / --key-stdin
  优先（--key 兼容+迁移提示）③凭据形态串 stderr/stdout/账本边界统一
  [REDACTED] ④outcome 锁 fcntl.flock 持久锁文件（内核代持自动释放）+
  Node 锁 rename 原子接管（unlink 型 compare-delete 竞态弃用）⑤real 授权
  生命周期门（任务须 succeeded+terminal）⑥控制台证据核验（版本精确对
  target、dry-run 已定义形、2xx 形态不符 fail-closed）。

## 0.1.52（2026-12-22）（U3 断线续查）

### 新增
- **U3 升级事务面与控制台闭环（#196，SDD docs/sdd/2026-12-20-upgrade-and-routing T-08）**：
  CLI `upgrade plan`（材料摘要计算+私有缓存就位+计划面输出）/`apply`
  （D1 确认串=计划标识重放+live 漂移即时拒绝+前台驱动｜--handoff detached
  交接）/`status`（离线同源查询+可执行指引）；网关 GET /admin/upgrade/jobs(/id)
  白名单快照（16 位 hex 验形防穿越）+POST plan|jobs 提交面（材料路径一律
  服务端从私有缓存派生，body 仅 target_version；同键幂等复用、计划冲突/
  失效/确认不符 409 明确原因；real 验证模式显式拒绝——D3 顺延 0.1.53）；
  控制台升级流程确认/结果/断线三视图（sessionStorage 仅存任务 ID，断线仅
  退避重读绝不重发，旧版网关 404 降级 CLI 同源查询指引）；监督循环 runOnce
  接线（脱离发起端；锁冲突跳过不抢、fatal 不杀循环）；执行器占位 blocker
  摘除。
- **安全复审五项收口**：①备份改受管成员镜像（与网关 backup_data_root 同形：
  成员表+WAL 成对+secrets 动态成员（oauth 域不入）+manifest 对账+私有
  tmpdir 原子改名+fsync；跨语言成员表机械比对测试托底）②请求库三态
  absent/unreadable/版本——不可读 fail-closed 阻断（schema_unreadable）
  ③目录量测超深抛错（磁盘按 unknown 阻断）④createJob 注册表 O_EXCL 互斥
  （同计划不同键并发恰一份在册；死主锁接管）⑤实例归属双源核验
  （launcher.json × gateway.lock 逐项相符+活进程）。

## 0.1.51（2026-12-22）（U2 升级执行器）

### 新增
- **U2 独立升级执行器（#190，SDD docs/sdd/2026-12-20-upgrade-and-routing）**：
  任务持久化（jobId/幂等键/计划摘要/备份引用/回退次数，零凭据明文）+前缀/根
  目录 O_EXCL 双锁+确认绑定精确计划（D1：过期/伪造拒绝）+状态机全序迁移
  （prepared→rehearsed→draining→backed_up→switching→verifying→committed→
  succeeded；回退支线 rolling_back→rolled_back/recovery_required；committed
  持久化后只允许向前）+drive 监督内核（断点续办零重放+失败四态分派）+
  切换/备份真实 handler（维护标志/整代备份含 WAL 边文件/受控 npm 写口/
  runtime marker 核验/离线材料摘要试跑）+systemd 用户级薄壳生成器+独立状态
  目录+只读救援命令。D2 准入 precheck 单写口（管理器/磁盘/旧包缓存/兼容证据/
  跨库迁移五例阻断）。

### 契约
- 升级器只消费已发布产品；外部动作前意图先持久化；回退单一持久化身份、
  仅一次自动回退，失败转救援（recovery_required）不重复尝试。

## 0.1.50（2026-12-21）

- 控制台和 CLI 提供只读版本检查，区分安装包、进程、运行时与页面版本。官方发布检查支持缓存和离线状态，升级前置条件未满足时列出阻断原因。

## 0.1.49（2026-12-18）（#/cloud UI 精修）

### 变更
- **模型目录精密行列表（#181，工作单 39cc）**：弃 `.af-quota__*` 卡复用（归还
  用量观测独用）→ `.af-model-list`/`.af-model-row` 单列精密行（左右两区 grid
  对齐，名长差异零换行错位）；**VL 三态胶囊**——SVG 眼/斜眼/虚瞳字形+语义文字
  （VL 已支持/纯文本/VL 未标）替代 `VL✓/VL✗/VL—`，浅绿微光/中性/虚线轮廓全走
  token+color-mix（零字面量，双主题协调）；**状态过滤条**——已启用 N/共 M 计数
  +全部/已启用/未启用筛选（纯视图态，计数与渲染同源）；「设置别名」幽灵按钮
  （hover 显底，原地行内编辑不变）。
- **ProviderDetail 容器与表单**：包规范 `.af-card`；顶栏左开关+名/右探测+幽灵
  删除（未武装不刺眼）；四表单字段收 `.af-form-grid2` 2 列栅格（<760px 单列）。
- **全站控件微质感**：`.af-input` 统一 34px/8px 圆角+focus 柔和 accent 光晕；
  `.af-btn`/`.af-md__item` 120ms ease 过渡。

### 契约
- 既有 data-testid 全保留；label 边界维持 T0-1 契约；VL/别名/勾选写口业务
  语义零变更（VL 展示文案 3 处测试钉随视觉等价改写，+1 过滤条行为测试）。

## 0.1.48（2026-12-18）（收口 patch：诊断面损坏域降级）

### 修复
- **/admin/diagnostics 损坏域 200 降级（0.1.47 遗留注记收口）**：pools/cloud/
  profiles/engines 四配置读各自域级降级（损坏域传 None → 既有 isinstance 检查
  如实标 false），被诊断对象损坏不再落外层 500；外层 except 保留给真自身故障
  （lock/oauth/ledger 读面）——「诊断面永不 500」语义对齐
  config-domain-effect-matrix.md（此前仅 /admin/config/version 明示）。
- **解析失败项补修复建议**：pools/cloud 解析项增 next_step（Q07 契约「异常项带
  next_step」既有缺口；仅 ok=False 渲染，正常态零影响）。

### 变更
- docs/sdd/2026-12-13-product-quality/progress.md：Q05–Q14 对齐
  dual-line-schedule（Q13=发布验证实跑状态 0.1.40–0.1.47）。

## 0.1.47（2026-12-18）（Q12 server.py 按域拆分 + Q14 文档与限制终审）

### 变更
- **Q12 T1 server.py 三步拆分（parity-only）**：Handler 类方法按域迁出
  config_handlers.py（4 方法+校验/键助手+常量族）/ security_handlers.py
  （10 方法）/ engine_handlers.py（10 方法+助手+`_ENGINE_ACTIONS`）；server.py
  4030→2521 行；依赖经 ServerDeps 前缀注入（cloud_handlers/pools_http 同型）；
  新模块禁反向 import server（config_diff 既有反向引用一并解除）；每步全量
  pytest 1729 passed 等值（1 skipped 前后一致）；路由内核与前端业务零行为变更。
- **Q14 T3 文档与限制终审**：README 六区行对齐现行控制台；known-limitations
  九条终审计 sweep（1→0.1.43、2→0.1.40、3→0.1.44、4→核销、5/6→0.1.46、
  7→0.1.40、8→0.1.42 重审保留、9→本版收口——九条全数有主）。

### 新增
- **bind-mount denylist 验证钉（#9 收口）**：test_bind_mount_denylist.py 6 例
  （根/系统目录、symlink 逃逸 realpath、socket 文件、docker.sock 运行时名、
  普通工作区放行、启动复检同 denylist+缺径拒绝+换链逃逸+受保护 env 键）。
- **A07 双根隔离演练测试**：导入注册/二次应用幂等（status noop）/旧源掩蔽新根
  可用/回滚还原配置且零触碰 models/（3 例）。
- **A11 Vitest 5**：vitest 5.1.2 + jest-dom /matchers 显式 expect.extend（5.x
  模块级 extend 不粘着）+ Assertion 双参 d.ts；npm audit 0 漏洞。

### 修复（随包文档干净环境首通+卸载演练抓出）
- **doctor config_integrity 聚合对齐契约**：unknown（新根/未部署）与
  external_versioned（合法外部改动）不再误告警「外部直改域」（干净首启曾顶层
  ok:false）；告警集合对齐控制台 IntegrityCard={external_unversioned,
  corrupted}（config-domain-effect-matrix.md 外部直改节）。
- **ATLASFABRIC_HOME 兑现**：lib.cjs resolveRoot 单写口（--root >
  ATLASFABRIC_HOME > ~/.atlasfabric，与网关 config.py 同优先级）；start/status/
  stop/doctor 四命令此前静默忽略环境变量（随包 README 承诺 vs 行为不符）。

### 遗留注记
- cloud 域损坏时 /admin/diagnostics 500（兜底 except 把被诊断对象损坏同归
  「诊断自身故障」）——server.py 本版红线面不行动，待裁决。
- 策略扩展独立审视（预设裁决）：时延感知不引入——维持确定性路由内核，本条即
  文档记录。

## 0.1.46（2026-12-17）（Q11 性能基线+托盘收口；0.1.47 补录随包账）

- 产品包 0.1.46（Q11 性能基线+托盘收口，三版串行第二棒；**零路由/前端改动**）：**perf-baseline.py（stdlib-only 七节实测）**——包体大小（对照 0.1.40 基线）、首屏 API 装载序列（9/9 对照基线 9）、60s 轮询开销、SSE 经网关 vs 直连 TTFB 差（最小桩真实流形）、SQLite 0/1k/10k 三点+长列表（路由长列表无需虚拟化的实测依据，A09 收口）、RSS/FD/5xx soak 采样门禁；**1h soak 发版门禁 PASS**（8h/24h 异步命令落报告）；**托盘 #6 收口（含真实缺陷修复）**——真回环慢对端钉+实证滴流形可越过 2×timeout 上界（read(n) 跨 chunk 累积阻塞）→ read1 逐可用块+读前 deadline 判，总预算真实钳住；**托盘 #5 收口**——read_bearer_key 真函数三态钉（语义不变，状态读面已不调用）；known-limitations #5/#6 关闭行+baseline A09 关闭。

## 0.1.45（2026-12-17）（Q10 六工作台打磨+空池删除；0.1.47 补录随包账）

- 产品包 0.1.45（Q10 六工作台打磨+空池删除，三版串行 0.1.45→46→47 第一棒）：**空池删除**——编辑态「删除路由池」（候选未清空禁用+提示；清空后二次确认经既有 PUT /admin/pools CAS 写口移除；409 冲突保留抽屉如实提示）；**剪贴板兜底（F07 收口）**——lib/clipboard.ts 统一口（clipboard→execCommand 回退→手动框三形 verdict），修复 navigator.clipboard 缺失时假报「已复制」，全站复制点单口；**Drawer 键盘闭环（F11 收口）**——ui-kit Drawer 单点四契约（初始焦点/面板内循环/Esc 关闭/关闭焦点恢复触发钮），全站调用方零改动；**六区矩阵**——e2e zones.spec（六区渲染+390×844 防溢出+导航闭环+500 异常态+受限态+剪贴板受限不假报，10 用例×8 project）。

## 0.1.44（2026-12-17）（Q09 配置生效闭环+契约源+floor 收口；0.1.47 补录随包账）

- 产品包 0.1.44（Q09 配置生效闭环+契约源+floor 收口，#172；工作单 39cc + 实施中增补 T0）：**T0 三高优回归修复（增补工单）**——CloudWorkbench 模型卡 label 误触、「刷新远端目录」真实化（POST /admin/cloud/discover+candidates 渲染）、VL（supports_vision）三态打标回补；**T2a 配置备份与恢复**——`GET /admin/config/export`（脱敏导出，零明文门禁钉）、`POST /admin/config/diff`、提交成功快照钩子（backups/last-good/ 滚动 5 份）、`GET /admin/config/snapshots`+`POST /admin/config/restore`（CAS 预检 409 逐域如实+integrity 基线重建）；**T3 AF 原生域契约源（A02 收口）**——af-native-api-contract.md 单一事实源+防漏登钉（21 端点双向同钉）；**T4 floor 可停用（known-limitations #3 收口）**——floor_models=(enabled∪specs)−disabled_models+provider-models 写口+声明面解锁勾选；**T1 六态+草稿守卫**——ConfigStateBadge 六态+useConfigDraftGuard 双标签页草稿保护（绝不静默覆盖钉）+SettingsWorkbench「配置备份与恢复」卡。

## 0.1.43（2026-12-17）（Q08 指标可信度与观测增强）

### 新增
- **真实全局分位（F05-a 收口）**：/api/metrics totals 增 p50_ms/p95_ms/
  ttft_p50_ms/ttft_samples——窗口全部原始样本直算（无身份标签，凭据门不
  影响）；by_model 加权平均统计错误废止（黄金样本：90×100ms+10×1000ms →
  全局 p50=100）。
- **逐日趋势序列（#1 收口）**：GET /api/metrics/daily?days=N（1..30 非法
  回退 7；本地时区自然日桶+空日补 0；no-store 只读）；总览台「近 7 日逐日
  趋势」卡与「多窗口累计对比」分离。
- **控制台四态**：请求失败/权限不足/空数据（绝不误报「需钥匙」）/正常有数；
  指标卡常驻 phase 徽章。
- **《指标字典》**：docs/architecture/metrics-dictionary.md——五端点口径
  单一事实源（窗口/样本/单位/刷新/缺失-受限-失败语义/费用估算规则）。

### 变更
- **v0.1.42-1（Mac 抽查从紧挂账）**：/admin/diagnostics holder_alive
  /proc Linux-only（darwin 假「陈旧锁」）→ 复用 engines.py pid_alive
  （os.kill 跨端）+接线钉。
- UsageWorkbench：请求表增「物理模型（落点）/方向」（direction v7 列）列，
  轨迹展开补 direction；余额依据显式标注（上游探针/OAuth 窗口视图；无单价
  不折算实付金额）。

## 0.1.42（2026-12-17）（Q05–Q07 首次接入/访问保护/自助诊断）

### 新增
- **Q05 首次接入**：`start` JSON 增 `tray` 键（additive）；网关总览首次接入
  引导卡（空态三入口+跳过记忆）；池页 F08 空态快建首池/三入口；导入配置
  深链 `#/settings?import=1`。
- **Q07 自助诊断**：只读端点 `GET /admin/diagnostics`（7 域聚合，回环门+
  no-store+零副作用，异常项带 next_step）；`atlasfabric doctor` 网关运行时
  只读合并（与控制台同源）；控制台自助诊断卡（逐域/next_step 路由链接/
  重新检查）；故障注入三场景验收（端口占用/池悬空引用/运行时缺失）。

### 变更
- **Q06 访问保护（F06 收口）**：鉴权卡单一三态呈现（矛盾并列消除）；
  按钮文案改口「启用 API 密钥保护/允许本机免密调用」（语义零变更）；
  生命周期钉（签发一次性回显/一键填入内存会话/刷新即清/localStorage 零
  明文/最后一把吊销强提示）；known-limitations #8 重审维持保留（窗口本体
  =服务端撤销/刷新竞态，缓解链实证在位）。
- reconcile/reset 写操作显式隔离「手动维护」折叠区。

## 0.1.41（2026-12-17）（清理与 responses 剥离）

### 变更
- **旧前端下线（A04 尾/A10 核销）**：`src/features/*`+`src/islands/*` 全量移除；
  活跃消费面（configSync→`src/lib`、PoolEditorPanel/CandidatePicker/reorder→
  `src/workbenches/pools/`、IntegrityCard/ImportCard→`src/workbenches/settings/`）
  先迁后删；构建链收敛（`build` 纯 `vite build`，islands 逐岛构建退役；
  dist/ 不再产 islands 子树）。IF 宿主岛面收敛（R-O5-2 兼容期结束）。
- **Responses 转换族剥离（parity-only）**：12 符号+内部私有件自 pools_http.py
  迁新件 `atlasfabric_gateway/responses.py`——严格单向依赖（stdlib+translate
  叶模块，禁反向 import server/pools_http）；池域按名导入、server 直导。
- **Q38-7 收口（方案 (a) 实现化）**：native 非 200 = 该候选**终态原形透传**
  （不切发不桥回，D-Q38-2 落地）——合规 JSON 错误体逐字达客户端（≤64KB 采样
  上限），非 JSON/超长体走脱敏信封兜底（上游体内容不回显）；上游 Retry-After
  头原值随终态透传；429 账号冷却写口保留（选号面状态与响应整形正交）。
- **记账 direction 枚举钉**：requests 表 v7 迁移补列（原子事务形态保留）；
  枚举 chat/anthropic/responses_native/responses_bridge——responses 面
  native/桥自此在 ledger 可辨（Q38-3 残留收口）；未达传输行 NULL 不造假值；
  /api/requests 受限白名单收录（固定枚举非身份字段）。

### 台账
- #141/#144/#151 留痕关闭（#144 升级 SOP runbook 吸收主干；
  tray 旧句核销——主干现行为已是修正语义）；排期 v3 0.1.40 已发标注；
  migration-baseline A04/A10 核销行回填。

## 0.1.40（2026-12-17）（v0.1.40 云端+路由收口）

### 新增
- **/v1/responses 原生直发（Q38，#167）**：provider 级 `native_responses`
  （契约 v1.7，激活 D4′ 预留位）生效——`RuntimeView.responses_native`
  fail-closed；直发路径 `_openai_responses_path()` 路径矩阵（base 末位 /v1
  有无自适应）+ `ResponsesSseScanner` SSE 直通泵 + `_responses_usage_of`
  用量入账。裁决钉死：传输分流选择不变（D-Q38-1）；直发失败不降级桥接，
  错误如实透出（D-Q38-2）；S2 无状态门控 4 顶上限（Q38-4）。
- **console Device Flow 轮询闭环（P0）**：FlowPhase 状态机
  （idle/authorizing/polling/done/expired/gone/error），按
  max(interval_s,2)s 轮询 `GET /admin/oauth/login/<flow_id>`；done 停表并
  刷新账号/配额/厂商三查询；expired/倒计时归零终态；404→gone 终态（区别
  于 502 暂停）；连续 3×502 暂停；卸载清理定时器 + 代际序号防旧回包串扰。
- **console 四端点接线**：OAuth 解绑（DELETE /admin/oauth/<account_id>，
  两击式）、接入源删除（DELETE /admin/cloud/providers，两击式）、别名行内
  编辑（POST /admin/cloud/provider-alias，最新指纹 CAS，409 如实提示）、
  配额手动刷新（POST /admin/quota/refresh）。
- **console 面板重构**：左列表状态灯（启停）+ API Key/OAuth ×N 徽章；
  余量探针/配额摘要结构化（每账号窗口行+百分比条，70/90 分档着色，弃
  JSON.stringify 整行 dump）；两步式添加抽屉（先选形态后出凭据，
  S7i-2 per-预设键控保留）；导航 模型池→路由池组。

### 变更
- **known-limitations #7 收口**：池面 OAuth 上游 429 → 账号冷却
  （`OAuthLedger.note_429` 记 Retry-After），`_cloud_oauth_pick` 跳过冷却中
  账号；池 429 与账号冷却联动（R-O4-1 语义修订，测试翻绿）。
- **直发路径单锁快照**：`_snapshot_routing_state()` 单 `_ADMIN_WRITE_LOCK`
  事务取 engines/cloud/upstreams 三态（Q37R-1 锁纪律延伸至直发面，
  消除跨锁代际窗口；栈过滤仪器钉 tests/test_direct_snapshot.py）。
- **版本戳同源（用户裁决）**：面板 dist 版本改读
  `packages/product/package.json`——0.1.40 起 npm 版本与面板版本一致
  （console manifest 曾停更 0.1.34 致脱钩三版）。

## 0.1.39（2026-12-17）（Q37R follow-up 锁纪律+测试鲁棒性）

### 变更
- **classify 锁纪律存量四面同修**（Q37R-1 同款修法延伸，#165）：`_engine_runtime_states`
  （classify→port_owner lsof/fuser timeout=5s/引擎）移出管理写锁——锁内零进程
  spawn 只做配置快照。四面：`_pool_servable_view`（管理+数据面共用投影）、
  `_handle_pools_dry_run`、`_handle_pools_status`（块4 T3/T5 同型存量）、
  `_handle_pool_inference` 池转发热路径（数据面每请求押管理锁跑 lsof——最劣面）；
  engines_cfg 锁内快照传入（S5b #2 事务代语义保留），selection 输入零重读。
  锁保持仪表钉 tests/test_q37r_lock_discipline.py 四面（RED 4→GREEN 4）。

### 测试
- **s5b 同代一致性计数器抗背景读者**（#166）：wrapped 栈过滤只计网关请求分派帧内
  读——0.1.38 发布三连实证 flake 源（后台健康探针游离读误触发第 4 读翻转点）消除，
  请求路径恰 2 读不变量与混合代 TOCTOU 钉原样保留。

## 0.1.38（2026-12-16）（Q37 路由解释面与视觉缺省翻转）

### 新增
- **路由解释面**：`/admin/pools/routing/explain`（`?dry_run=1`）——四连问消融共用
  `_resolve_direct_target`（不复制判断树）；配置域 `_ADMIN_WRITE_LOCK` 段单次加载、
  classify 锁外（Q37-1 并发纪律）；响应零秘密白名单透出；dry-run 补 vision 参与解释同判。
- **视觉缺省翻转**：select_pool 云候选带图条件改允许名单制——未标 `supports_vision=true`
  = vision_unsupported（显式 false 同判；local/profile 面不适用）；
  `RuntimeView.vision_known_yes` 双键填充（读失败=空名单 fail-closed）。

### 变更
- **评审轮 Q37R 四项修复**（altasfabric-review 有条件通过→修复转通过；mac 抽查 4/4）：
  Q37R-1（Important）explain 面 engine_states/classify 移出管理写锁（lsof 子进程
  不押锁），build_runtime_view 全快照显式传入零二读；Q37R-2 vision_known_no 死代码
  全删（允许名单翻转后零消费）；Q37R-3 视觉元数据读失败 fail-closed 钉；
  Q37R-4 Q03 语义残留命名两例对齐允许名单语义。
- **软偏好排序方案撤销**（T3/T4 revert，用户裁决）：V1-V8 前提被池写校验「priority
  池内唯一」否证——确立两层分离原则：配置阶梯=偏好表达位，路由层不做隐形重排；
  死代码不出主线。Q03 两测试翻转对齐新缺省（unknown 不排除→排除；探测例改用已打标者）。

### 契约
- providers-contract.md model_specs 行翻转语义：允许名单+打标入口闭环
  （console 视觉勾选/provider-models tag）。

## 0.1.37（2026-12-16）

- server.py 按域拆分基建：cloud_handlers（云端域）+ pools_http（池域+Responses 族）
  + 留守入口/数据面核心——零行为变化（parity 34 格逐字同+e2e 71/0/3）。
- 分域门禁收编新模块（双线 0.1.38 起步）。
- 版本镜像第四位补：package-lock.json 内嵌版本同步（0.1.34 滞后修正）。

## [0.1.36] - 2026-12-15（Q04 引擎状态及 start/restart 契约）

### 新增
- **restart 原子动作**（D1）：`POST /admin/engines/<id>/restart`——mgr 内 stop（幂等）→start 组合（docker/foreign/sleeping/回滚/秒退快失败语义全继承）；单一 verdict（status=restarted+previous 明细）；start 失败=既有 502 engine_start_failed 契约。
- **spec_match 接管证据**（D2）：`/api/engines` 视图增三值字段 match|drift|unknown——spec 指纹（canonical json sha256）于进程/docker/adopt 三写点入 StateStore；**unknown 缺省**（升级前存量/无指纹不假报「需重启」）。
- **CLI status 引擎摘要**（D3）：`atlasfabric status` 增 engines 投影（id/ownership/health/spec_match；best-effort 读失败如实 null）。

### 变更
- **控制台待重启标志清除双门**（F03 误清根因收敛）：动作 verdict.ok ∧ 服务端 spec_match==match 才清（unknown/drift/读失败保留——localStorage 降级提示性，服务端真值自愈）；重启按钮改单动作 `/restart`（旧 stop+start 组合退役）；409 并发呈「重启中」非错误横幅。
- **release-probe D6**：制品直链超窗自动 npm-pack 旁路核验（散列门槛不变；PASS 记「直链/旁路」形态）；④改 start-then-check（装机→起服→doctor marker→净停）；SOP 注记入 runbook。

### 契约出证
- 失败路径矩阵终表：六态（停止失败/启动失败/超时/回滚/异常退出/正常就绪）×四维（进程/就绪/资源归属/重试入口）全锚+reaper-409/sleeping 增格；restart×sleeping 醒转继承（Mac 收编①先行钉）。

## [0.1.35] - 2026-12-15（Q03 模型池与路由）

### 新增
- **上游鉴权 scheme 可配置**（#21 契约①）：per-provider `anthropic_auth: x-api-key(缺省)|bearer`——anthropic 原生面（直通/反向桥）与探针面按 scheme 选头；池/直路/OAuth 切号/探针四站单写口（`cloud.apply_upstream_auth`），缺省=现行为逐字节不变；仅认 Bearer 的 MaaS 网关（#21 真实故障：x-api-key 恒 401）经 provider 编辑器下拉或 API 可配。binding/profile 面同字段。
- **N13 媒体回落（裁 a）**：带图请求排除显式声明 `supports_vision: false` 的云候选（`vision_unsupported` 排除族）；caps 未知不排除（保守缺省）；local 候选不适用。
- **console**：provider 编辑器增「Anthropic 鉴权头」下拉（x-api-key 缺省 | Authorization: Bearer）。

### 契约出证
- anthropic 原生面响应形状矩阵：passthrough SSE×双 scheme 逐字节透传（池/直路双面）+`anthropic-version` 恒发钉死（协议版本头，两 scheme 同发）。
- 六核对面矩阵（选择/写入/重读/试算/实发/请求记录 × 失效候选/媒体回落/含斜杠 ID/同名跨源/开关策略）全格有锚；含斜杠物理模型 ID 三面补例；#7 池 429 双零痕迹出证（账号冷却账本+跨请求冷却面均零写）。

### 变更
- known-limitations #2 行号修正（T6 终修漂移）；#3 契约钉死（floor 变更留 Q09）；#7 出证完成（O5 窗口联动裁决仍开放）。

## [0.1.34] - 2026-12-14（Q13 发布链韧性 + 0.1.33 验收收口）

### 新增
- **发布四态探针**（D1/D2，C1 裁决形）：`scripts/acceptance/release-probe.sh`——元数据在册（tarball+attestations 双件套，att 滞后单列等待态）/制品可取/散列一致（不符 exit 2 即停）/安装成功（散列已验字节隔离装机+doctor 版本戳核对）四态；有界退避（15min 起步=四样本校准）；超窗留最后状态+诊断（勿据此重发，#134 第七例判据）。
- **发布链韧性仿真 e2e**（D3）：d1-release——「在册后断网」（rc1+最后状态诊断，不误判写未落）+「制品暂不可取」（①②两态分列）两景钉探针语义。
- **同件升级与恢复演练**（d2-upgrade-paths）：同版本重装（配置/数据保留断言）+残树自愈（中断解包现场→marker-last 重解包收敛）+跨版本升级真链腿（0.1.33→0.1.34，双候选件在位自启）。
- **doctor 版本戳**（C2 改判形）：`runtime_marker_version` 字段（runtime/.extracted 显式化；升级后验证=doctor 对版本戳+演练断言）。

### 验收
- **0.1.33 验收收口**：两轮证据归账（product-e2e 63/0/3 重跑绿；Playwright 24 红定性=冷启动噪声+F03 设计语义冲突，collapse 保留+首访默认展开裁决②）；冷启动机制钉死（persistent root+ensureRuntime 重萃取窗）；双端对账元级闭环（Release sha 与同树构建一致）。
- **runtime 版本戳机制复核（T4）**：marker-last 设计中断安全，无缺口零改动。
- Linux 全链 e2e PASS 69+ / FAIL 0（含 d1 两景+d2 升级演练）。

## [0.1.33] - 2026-12-14（界面优化：模型池重设计+六页布局） - 2026-12-14

- 模型池标题支持折叠，保留首选摘要，可批量收放并在当前浏览器记住状态。
- 控制台支持直接新建和编辑模型池、预览插入顺序、拖动及指定位置调序。分开展示配置首选和 OpenAI 路由预估。调整六页导航与布局，窄屏用量表格可独立滚动。

## [0.1.32] - 2026-12-14（known-limitations 九项三态处置批）

### 变更
- **known-limitations 三态处置**（#138，逐条对照 0.1.31 后代码实证复核）：8 项**保留**（接受态：①四窗累计归 Q08/O5 窗 ②responses dry-run 桥语义等价（0.1.29/30 单写口强化）③声明面 floor 语义（缓解面更新：MP06 候选级 enabled 在位）⑤托盘凭据同信任域（R-O6-4）⑥轮询上界有界 ⑦池 429 冷却独立（R-O4-1）⑧revoke 窄窗可恢复 ⑨docker denylist v1 对抗性加固位）；1 项**失效**（④requested_model 显式闭环记录完成使命——v6 schema+单点脱敏在案，历史暴露行不存在于任何已发布版本）。
- 九项处置 stamps 入 docs/known-limitations.md（每项=三态+依据+代码实证位）；V3 出口判据③「known-limitations 仅存接受态」达成基线。

## [0.1.31] - 2026-12-14（Q01 双机验收收口 + Q02 数据恢复 + H1/H2 硬化）

### 新增
- **Q02 数据恢复 verify-then-switch**（#136 C1，Mac 裁决）：`restore_data_root` 三相化——暂存（候选整体落 `.restore-stage-<pid>/`，陈旧代先清）→ 验证（manifest 对账 + 库候选 TRUNCATE checkpoint 折叠 wal 帧后 `quick_check`）→ 切换（pre-restore 快照 + 逐文件原子落位）。损坏备份拒切、目标零变更、原始备份保留（fail-closed）。
- **Q02-F01 修复**：备份成对捕 `-wal` 入 manifest（0.1.30 及以前只拷不回）——restore 补全同代 wal（未 checkpoint 已提交帧随恢复存续；旧代备份按文件在位对账；manifest wal 条目越界/无主库 fail-closed）。
- **Q02 pre-restore 快照**（D3）：切换前快照失败前受管集 + sidecar + secrets 现场至 `data/backups/pre-restore-<ts>/`；成功后清上一代，中断轮由下一次成功 restore 清（恢复永不成功时失败前现场仍存）。
- **Q01 终态判据门**（D6/F04）：`scripts/acceptance/require_terminal.sh`——被测脚本退出 0 且末行恰为 `PRODUCT-E2E PASS` 才绿（失败/超时/缺行/尾噪全红）；CI product-e2e 步骤经门；六态自测（含 tee/pipe 子进程形态）。
- **H1 secrets 模板形态双写口拒收**（C3，Mac M1 提案强制修正）：`config.write_secret` + `cloud.secrets_set` 同则拒收 `${` 形态（IF 代模板串非密值，入 secrets 必假红）；单值面精判 400 `invalid_secret_template`（probe 前 fail-fast），PUT 多值面 CAS 前整批拒；`$` 非 `${` 形态放行；读路径不追溯。
- **H2 provider-update 未知字段 400**（C2，Mac M1 提案）：白名单外字段回 `400 {error:unknown_field,fields:[...]}`——此前静默 no-op 回 200（IF 时代字段名 `replace_key`/`new_key` 假成功，Mac M1 实证）。

### 变更
- **Q01 清理归属收敛**（D7/F12）：e2e docker 镜像 tag 本轮 token 化（`e2e-$RUN_TOKEN`）——trap 不再 `rmi` 固定 tag（他任务在用不受伤）；容器 ID start 后登记、trap 按 ID 清 + 固定名兜底扫；stub PID `.pids` 登记保持主路。
- **28b 回退演练代数断言**改数 `pre-upgrade-*`（`pre-restore` 域为 D3 快照另计）。

### 验收
- Q01 判据（spec）：双机适用用例通过 + 跳过有原因 + 末行 `PRODUCT-E2E PASS`——Linux 侧本地全链 PASS 63 / FAIL 0 / SKIP(platform) 3 + 终态门 PASS（含 z0 token 化镜像真 docker 全链、28b 三相回退演练）；darwin 侧同则 Mac 出证（C4）。

## [0.1.30] - 2026-12-14（池重设计主块 MP03-09 + 探针路径首项）

### 新增
- **探针路径首项**（#129 实测后续，Mac 实证）：`upstream_face_path` 单写口归一探测面四位路径（列模型/补全 × openai/anthropic）——AF 裸 base 约定下探测与路由桥永不分叉（0.1.29 残余假红清账）。
- **MP03 共享排序**（D3/D12）：`reorder.ts` 单写口（上移/下移/置首/置尾/指定位置——拖拽/触摸/键盘归一）；未实际变化不重编（历史稀疏优先级保留）；no-op 不发 PUT。
- **MP04 候选选择器**（D4）：分来源搜索+多选+已在池标识+插入位三态（追加/首位/指定位置）+取消零写入。
- **MP05 创建/编辑宽面板**（D5/D8）：同一面板；命名校验（fabric- 归一）；预算钳制（1–10 次/1000–300000ms）；保存一次 CAS、取消零写入、409 冲突草稿保留；空态直接新建。
- **MP06 开关与六预设**（Mac 双契约）：候选级启停**网关侧排除**（pools.py 选择器 `candidate_disabled`/dry-run 投影/发现面同源——防显示/路由脑裂；validate 候选 enabled 透传 bool 校验，缺省=启用）；六预设纯前端映射（按序回退/本地优先/云端优先/仅本地/仅云端/固定首选——稳定分组保组内序，零 schema 扰动）。
- **MP07 批量管理**（D9）：勾选制（初始零选中、批量按钮禁用）+影响预览（逐池目标+无就绪风险标注）+确认一次提交；未勾选池零改动（旧「可见即改」撤除）。
- **MP08 路由测试**（D10）：管理面实发测试 `/admin/pools/real-test`（显式触发+1-token 强制+池路径全链记账）；dry-run 零推理语义保持；结果与 /api/requests 账行对照。
- **MP09 联合验收（控制台面）**：Playwright 四视口×双主题矩阵 24/24（3 场景）。

## [0.1.29] - 2026-12-14（正式发布） — 2026-12-14（紧急插队块：R1 池页呈现回归 + R2 探测假红三机理）

### 发布链记录
- **tag/Release**：`v0.1.29` @ main 合并提交 `87093d7`（#129；7716e8b 仅 docs 增量、产品 tgz 等值——Mac 独立重建实证）；Release 正名资产 tgz+`.sha256`（验收原件直发）。
- **双端验收**：vince-pc 与 Mac 独立构建全件逐字节同 `sha256=9694feb34dfb3f36c7957f57bf32aca4498d4f12512d605bbaf31f7907089d21`（60,297,870 B；tar 层 `0acf0cff93fb3397fd1818b637f12a9bbbc62c4dfc61b2fb89c2c6c96a6a29e8` 同；与 e2e 候选字节同=确定性二证）；Mac tgz 起跑 darwin e2e **PASS 63 / FAIL 0 / SKIP(platform) 3**（d0-probe 三断言全绿）。
- **publish**：run 49148847624 success（复核窗内落账——0.1.28 staged 事件后首发无复现；判据仍记 P1 修法建议）；npm latest=0.1.29，dist.integrity/dist.shasum 与验收件逐字同。
- **三验**：①复合判据 PASS（integrity/shasum/tag/Release 四对账）②CDN 全件逐字同 PASS ③install smoke PASS（正源装 0.1.29+doctor rc0）。
- **评审链**：外部评审（PR #128 review 6320613690，F01-F10 全收编+五裁决）→ Mac fresh-context 复核通过（2f121eb 合入门满足：e2e 63/0/3+pytest 环境基线+vitest 705/705，静态四要点核实）；CI 追修两轮（vitest exclude e2e/vite.config 三斜线）本地预推集扩为 typecheck+lint+vitest 三门。

### 新增
- **R2 探测层修复（#125 三机理+评审 #128 F06-F10）**：探针模型单写口 `_cloud_probe_model`（显式参数 > 厂家 enabled_models 首个（别名/spec 短名解析到实际 model_id）> listing-only）——三处硬编码 `gpt-4o-mini` 收敛，探测红绝不再由公共模型名制造；列模型 URL 按协议适配（anthropic 裸 base → `/v1/models`，尾 /v1 与 openai 不变）；探测结果**分阶段记录**（发现/补全：路径+码+脱敏头型，零明文 key）与**五级分级**（available/limited/auth_failed/unavailable/unverified_inference）+ 总体 overall（available/partial/limited/unavailable/unconfigured/unverified）——429=限流非正常，双协议一成一败=部分可用；`real-route` 一致性对照为**测试期强制**（单候选池探绿⇔路由绿、回落反例落请求账），运行时不隐式加第二次推理（裁决①B）；池页连通语义与云端页共享模型解析/状态分型、接口分立（dry-run 零上游推理钉）。
- **R1 池页呈现修复（#125 R1+评审 F01-F05）**：候选类型补 profile 三支映射单写口（local/cloud/profile——显示/搜索/去重/置顶/新增/保存回读共用，**带斜杠 ID** 首斜杠劈分）；缺失候选显式标注「候选缺失」绝不渲染 `undefined` 字面量且**禁止隐藏有效 profile 候选**；池卡默认展开**完整配置队列**（模型/来源/顺位/状态）+ 一键**可服务模型清单**（管理面投影 `/admin/pools/servable-models`——与数据面 `/pool/<name>/v1/models` 同视图，本机管理不输数据面密钥）；池健康五态（主力直达/自动兜底/不可用/已停用/加载·未知）按**配置首选**对照（首选冷却次选命中不再假显示主力直达）；池发现补 profile.model（physical_model 三类语义对齐）。
- **测试面**：pytest 新增 31（探针矩阵 8 格/四态/管理面投影/一致性对照/零上游钉）+ Playwright 首块 3 场景（首页队列/异常态两态/读失败横幅——真网关伺服单文件 dist）+ e2e common 打包态 provider-test 黑盒步（d0-probe，3 断言）。

## [0.1.28] - 2026-12-13（正式发布） — 2026-12-14（e2e 平台分层实施）

### 发布链记录
- **tag/Release**：`v0.1.28` @ `5f5ff8e`（#124）；双端验收全件逐字同 sha256=`9a34e396…ccbe`（tar 层 `6af6281f…54a0`）；Mac darwin e2e 60/0/3。
- **publish**：npm staged 态事件（exit 0 未 finalize→409→约 40min 自行落账）；publish.yml 复核判据 staged 盲区入 P1。
- **三验**：复合判据/CDN 全件逐字同/install smoke 全 PASS。

### 新增
- **e2e 平台分层（#121 方案 A 实施）**：单体 `product-e2e.sh`（1604 行）收敛为**编排器+三层套件**——编排器只做平台探测/套件选择/台账汇总（自身零断言，退出码=FAIL 数）；`e2e/common/*`（双端必须同绿，14 套件）+ `e2e/linux/*`（docker 全链/36a-c 托盘 linux 语义/deploy os 断言）+ `e2e/darwin/*`（deploy os 断言/zsh 语义回归）。**common 平台 lint 门**（CI：uname/OSL/平台字符串比较命中即 fail——合成 pack-id 数据串豁免，裁决字面按语义收窄已记账）；台账 SKIP(platform) 单列不算绿不算红；步骤编号与 pass/fail 文案原样保全（外部对账口径不变）。子壳隔离+**文件账本**（.ledger）+ set -a/export -p 快照回灌过墙——**回灌必须在主循环顶层**（函数内 declare -x=局部即弃，本次调试实证入档）。
- **pytest 平台纪律首批**（#121 §4）：`test_headless_silent_skip` 两处（s2/s1）显式注入 linux 语义——darwin 上不再挂死/快速失败（0.1.27 批次遗留测试债清账）；darwin 豁免语义由既有 darwin 测钉不变。
- **darwin 可移植性收编**（#124 Mac 复验 D1/D3+M1/M2）：e2e 脚本 `$VAR` 紧邻全角字节 14 处全量 `${VAR}` 包裹（bash 3.2 变量名并入地雷，linux UTF-8 不可见）；`stat_mode()` 入 lib.sh（能力探测分支，BSD/GNU 同形权限位输出），common 层 GNU `stat -c` 清除；CI lint 增两条纯文本钉（全角紧邻/common 内 stat -c）；fixtures 缺 tgz 路径改内联 FATAL（先于 lib source 不可用 lib 函数——M1）；剪贴板测试平台注入（M2，纪律家族第三处）。

## [0.1.27] - 2026-12-13（正式发布） — 2026-12-13（linux ELF 助手对称贡献）

### 发布链记录
- **tag/Release**：`v0.1.27` @ main 合并提交 `aa883c9`（#119）；Release 资产 tgz+`.sha256` 首传正名。
- **双端验收**：vince-pc 与 Mac 独立构建全件逐字节同 `sha256=30907ff245f0b78fac166c04cef7c16350ad6fb55efdcbbd34347be73329902b`（60,284,291 B；tar 层 `bb4785371585b96d8dbbd176718b29141c7457e813a77fd707c7c3fe2b0f28ec` 同）；**供应链里程碑：双 runtime tarball 跨机预送，零网络依赖对账链首次全程跑通**（对账全程 8 分钟，对照同日早间有网链路 5 次失败/3 小时——P3 镜像/缓存策略实证）。
- **publish**：run 49095701243 success；npm latest=0.1.27，time 在册 2026-12-13T10:10:30.569Z，dist.integrity 逐字同，attestations 在场。
- **三验**：①复合判据 PASS；②CDN 全件逐字同；③install smoke PASS（**ELF 差异点实证**：装树内 `_native/af-tray-helper` sha=`b351737c…2663` 与白名单同、真 ELF x86-64 PIE、doctor 实跑；0.1.26 装树无 native=预期差异）。
- 评审链：Mac fabric-reviewer 复评通过（@8e5c202 无阻断，CI 四门绿+独立核）；36b env 参序根因归入 #121 平台分层 shell 语义回归组。

### 新增
- **linux 托盘助手 ELF 工件入库（R-O6-5 对称贡献）**：`contrib/linux/af-tray-helper`（35,728 B x86-64 PIE，libgio/libgobject/libglib 动态链接；源 `af-tray-helper.c` 644 行 0.1.23 已入库）由 vince-pc gcc 15.2.0 `-O2 -Wall -Wextra` 编译，**同源同旗标双独立编译 sha256 逐字同**（`b351737c…2663`）；`build-info.json` 全记录（编译命令/依赖旗标/警告四条良性/确定性实证）+ `.sha256` + `.gitattributes` binary 钉。白名单双树双锁兑现 linux 侧：`native-allowlist.json` 增 linux-x64 条目（platform+format=elf），staging 统一双树（内容即锁：制品↔白名单交叉断言，`allowKey` 按 `rt.name` 树前缀锚定——双条目并存后泛匹配会串树的隐患顺手封堵）；magic-byte 审计 ELF 检测既有覆盖。e2e 36b 两处「helper 缺席」改显式 `ATLASFABRIC_TRAY_HELPER=/nonexistent`（ELF 入树后缺省解析恒命中）。

## [0.1.26] - 2026-12-13（正式发布） — 2026-12-13（runtime 升级自愈）

### 发布链记录
- **tag/Release**：`v0.1.26` @ main 合并提交 `2e5df7d`（#118）；Release 资产 tgz+`.sha256`（首传误名已删正名重传）。
- **双端验收**：vince-pc 与 Mac 独立构建全件逐字节同 `sha256=114080d5efc0f8a469094f87f431f16341d6aec3700e751ed257ea16b1129c7b`（60,272,973 B；tar 层 `47afb583ce666797043a46dc5013bdc4f375bfa885725f0892854ffff1233ed9` 同）；本链遭遇单日双机 5 次 GitHub 网络失败，经跨机 runtime tarball 中继完成对账（P3 镜像/缓存策略实证）。
- **publish**：run 49091780299 success；npm latest=0.1.26，time 在册 2026-12-13T09:29:08.977Z，dist.integrity 逐字同，attestations 在场。
- **三验**：①复合判据 PASS；②CDN 全件逐字同（读滞后约 2min）；③install smoke PASS（正源装+双 0.1.26 版本位+doctor 实跑；装树无 linux native=预期，ELF 自 0.1.27 入树）。
- 评审链：Mac fabric-reviewer 评审通过（独立 node --test 10/10 复跑）。

### 修复
- **运行时解包版本戳（升级 skew 自愈）**：`ensureRuntime` 原只认 `<root>/runtime/<rt>/.extracted` 在场即复用旧 runtime——npm 升级后网关代码永不更新、控制台资产从新包现读 → **每次升级必然前后端版本 skew**（0.1.25 Mac 真机实证：后端 0.1.24 + 控制台 0.1.25 → `/admin/cloud/discover`、`/admin/cloud/provider-models` 404，用户侧「云接入无法编辑/模型不显示」）。现 `.extracted` 记包版本戳，与当前包不符即拆旧树重解包（残留文件 hygiene，权限链保持 0700）；旧版 `'ok'` 标记视为陈旧 → **0.1.26 首启自动重解包自愈一次，免手动删 runtime**。TDD 双测钉（版本戳写入 + 陈标重解包/残留清除）+ 既有幂等/0700/缺包三测不动。

## [0.1.25] - 2026-12-13（正式发布） — 2026-12-13（M1 真机缺陷修正波）

### 发布链记录
- **tag/Release**：`v0.1.25` @ main 合并提交 `bc11b5c`（#115+[#116]）；Release 资产 tgz+`.sha256`。
- **双端验收（tar 层同 sha 判据之上的全件同实证）**：vince-pc 与 Mac 独立 fresh npm ci 构建全件逐字节同 `sha256=765314fd0bd09da9522e37a5045956096c1a180aec54b00f175bbf31ab625a38`（60,270,963 B；tar 层 `5a05ce582641f00a14d34c27f2b66dedcc3dabddd21acfc425a307098183f8e4` 同；构建面确定性重打 mtime 归一使跨平台全件同判据成立）；darwin 助手在包 `09698c64ff06a74f94c3f81ae37dcff3acf1cd9828119d1b0d64ce8eec58dca3` 与白名单双锁/0.1.24 工件全同。
- **publish**：run 49069480270 success（复核步复合判据第二战通过）；npm latest=0.1.25，time 在册 2026-12-13T05:12:52.885Z，dist.integrity 逐字同 `sha512-8FKSs9zqX5JsCxPtoASyqhs1HKXFA0CH74J6CojfgZ++TqPe332G+sfYfhpeJ72Kqz5D8ptWEWJWNream4dLcg==`，attestations 在场。
- **三验**：①复合判据 PASS；②CDN 全件逐字节同（首探 404=读滞后 2min，0.1.24 同族，等收敛后取证）；③install smoke PASS（正源 registry 安装+版本三处同+`doctor` bin 可执行；本机 npmmirror 镜像同步滞后 ETARGET 属正常读滞后）。
- 评审链：#115 Mac fabric-reviewer 通过（无阻断）；#116 本地 fresh-context 交叉 VERDICT-PASS（Mac ssh 四度不可达降级，§5 惯例）+ 三 MINOR 全收编。

### 修复
- **darwin 托盘无头门平台感知**：`is_headless` 原按 Linux 口径（无 DISPLAY 且无 WAYLAND_DISPLAY）判无头，而 macOS Aqua 恒不设 DISPLAY——`tray`/`start --tray` 在真机 Mac 前门静默 exit 0、托盘图标不可现（0.1.24 M1 真机实证：helper 制品 sha 三重对账完好、DISPLAY=:0 绕门后 helper 运行无错，缺陷独在门上）。darwin 一律不判无头（`platform` 显式注入供测试，同 `tray_helper.run` 惯例）；图形面可用性由 helper 在场性与降级/fail-visible 路径兜底（tray_helper.run 平台归一不变）。linux 无头口径不变；TDD 双测钉（单元面 + CLI 前门面）。Mac fabric-reviewer 评审通过（无阻断）；合入后 M1 免绕门复验 PASS（unset DISPLAY 直跑 helper 挂载存活）。
- **托盘菜单动作体接线（Bug C）**：两条托盘路径（standalone `tray` / `start --tray` 伴生）此前均未向 `tray_helper.run` 传 handler——菜单动作静默 no-op、真机点击零响应不可诊断。接线只读对 `open_webui`（浏览器开控制台，与 `open` 命令同 URL 口径）与 `copy_api_base`（剪贴板写 OpenAI 兼容面 `http://127.0.0.1:<port>/v1`，与启动器 `api_url` 同口径；darwin=pbcopy/wayland=wl-copy/X11=xclip）+ owned 专属 `stop_gateway`（SIGTERM 自有子网关，托盘随网关生灭自退；独立 tray 菜单本不含此项——A08 双重防御）；`dispatch_action` 未接线动作/回调异常改 stderr 一行提示（fail-visible，不再静默）。`start/restart_gateway` 与「随网关生灭」存在设计张力（父死托盘即退：start 不可达；restart 需停-起-重锚）——另账设计（block12 SDD 补账）。
- **JS 启动器 `start --tray` 旗标透传（Bug A）**：`parseArgs` 此前将 `--tray` 落入位置参数丢弃、`buildStartArgs` 无 tray 位——产品入口 `atlasfabric start --tray` 的 owned 托盘形态不可达。旗标全链透传（parseArgs→buildStartArgs→spawn argv）；e2e 新步 36g（buildStartArgs 单元断言）+36h（真启 `start --tray` 后 ps 实证子进程 argv 携旗标）。

## [0.1.24] - 2026-12-13（正式发布） — 2026-12-13（块13 收官审计）

### 修复（A 类）
- **云接入 enabled 单写口收敛**：保存体不再携带 enabled（开关=唯一写口，立即生效+失败回滚）；消除草稿镜像骑重锚指纹覆盖服务端开关态的并发窗口（O5 已知限制①）。
- **外部托管 key 端点移除死锁收口**：外部托管（env）key 下移除端点（显式 null）原被凭据确认门/探测门/外部键三路径全 400 拒绝——现在 removal-only（纯端点移除）直接持久化，重指向仍守确认门（旧凭据绝不自动发新域语义不变）（O5 已知限制③）。
- **docker 引擎 container_port**：spec 可选 `container_port` 表达容器内侧端口（缺省=宿主端口，零行为变化）——固定内部端口真镜像接入通道；写路径校验+发射面兜底。
- **托盘/网关杂项**：状态轮询 401/403 门控哨兵→降级警示（0.1.23 已随发）；impl-line gate 测试面豁免；publish 复核步 20min+复合判据。
- **控制台**：favicon 资产补齐（inline SVG）；版本位四镜像同步（console 包版本随产品位，footer 显示不再滞后）。

### 已知限制（首次文档化）
- `docs/known-limitations.md`：九项现状/影响/规避/重审窗口逐条落稿（趋势口径/dry-run 复用/声明面锁定/requested_model 闭环/托盘凭据面/deadline 上界/池路径冷却联动/revoke 窄窗/bind-mount v1 口径）。

## [0.1.23] - 2026-12-12（正式发布） — 2026-12-12（块12 O6 桌面托盘伴侣）

### CLI 三入口
- `atlasfabric open`：打开控制台 WebUI（缺省解析运行态端口，`--root/--port` 同参；失败 fail-visible exit 1）。
- `atlasfabric tray`：独立系统托盘伴侣（只读控制权分型——不控制非自有网关，A08 红线以「启停重启不进菜单而非置灰」实现）；无头环境（无 DISPLAY 且无 WAYLAND_DISPLAY）静默跳过，绝不阻塞网关。
- `atlasfabric start --tray`：网关启动后 spawn 托盘子进程（自有子网关全控六项菜单，`--parent-pid` 随网关生灭；spawn 失败仅记 warn 不炸网关）。

### 托盘后端：JSON 行协议双平台助手
- 协议单 Python 实现（`tray_protocol`）：状态推送行（三态闭合集 + 菜单模型整体推送）/ 事件行（动作闭合集校验；畸形、越集、超预算（64KiB）行 fail-soft 丢弃）。
- 后端选择（`tray_helper`）：助手制品在场（`_native/af-tray-helper`；`ATLASFABRIC_TRAY_HELPER` 可覆盖）= 协议循环（同态去抖、select 兼节拍事件排水、quit_tray 干净退出、stdin EOF 管道耦合生命周期——Python 侧退出助手随行；在场即坏 fail-visible exit 1）；缺席：linux 回退 gdbus 骨架（gdbus 缺失 fail-visible 如实报错）、darwin/其他降级 no-op——缺席≠故障，绝不阻塞。
- 助手源码入仓（`contrib/macos/af-tray-helper.swift` AppKit 哑渲染 + `contrib/linux/af-tray-helper.c` libgio SNI+dbusmenu 导出；接口签名自运行时库内嵌 introspection 实证）；二进制经双端编译 PR 锁定 sha256 入库（构建审计 magic-byte 白名单，空白名单当块封无扩展名原生后门）；本版发布时序=源码先行、**0.1.23 不等工件**（REV-O6-4 时序钉——helper 缺席降级面即本版 darwin/linux 交付面；工件 PR 于本版合入后独立线跟进）。

### 状态轮询三态映射
- running/degraded/stopped 判定表驱动（瞬态回退 cooldown/local_not_ready 与无落点计降级；配置形状类不计；池面不可得保守降级自愈）；节拍 5s 基值、连续失败翻倍封顶 60s、成功回基值；自有子网关形态父进程探测保持 5s 节拍不被退避放大。
- 安全收口：状态读面零凭据（回环免认证）、专用 opener 禁环境代理拒重定向（本地遥测不出机）、响应 1MB 字节预算超限拒收 + 读体硬截止（滴流响应总时长有界）、全链脱敏（异常文本不外泄、菜单永不展示密钥）。

## [0.1.22] - 2026-12-12（正式发布） — 2026-12-12（块11 O5 Console 工作台重塑）

### 六区四字工作台（12 岛收敛）
- 信息架构收敛为六区：网关总览 / 模型池控 / 本地推理 / 云端接入 / 用量观测 / 系统设置；旧 Hash 路由自动重定向（旧链接全可达，映射表逐条测试钉死）；旧 islands 暂留不删（旧宿主兼容，删除归档后置裁决）。
- 网关总览：平台自适应双硬件遥测条（darwin 统一内存分段推理预算 / linux GPU 型号+显存+利用率，工具缺失降级 unknown 如实呈现）+ 一键接入卡（多客户端接入片段同源模板 + 真实剪贴板复制，绝不改宿主外部配置文件）+ 近 1h 流量卡 + 趋势四窗柱状 + 今日活跃模型分布（凭据门内段，无钥匙降级引导）。
- 模型池控：Switchboard 池总览 + 行内切主（CAS 409 如实提示，绝不静默覆盖）+ 编排抽屉（候选 ↑/↓/移除/添加、双接入复制、三协议 dry-run——responses 复用 openai 形选择并标注桥语义）。
- 本地推理：Master-Detail 生命周期（启动/停止/切换/睡眠全映射既有 API，零新生命周期语义）+ 参数表单 + 需重启徽标（声明≠运行值契约）+ 重启 fail-closed（停止确认成功才启动，失败保留警示不强行拉起）+ argv/env 结构化 JSON 编辑（非法 JSON 阻断保存）+ 草稿 CAS 纪律（提交恒用草稿创建时 revision）+ 平台过滤能力包目录。
- 云端接入：Master-Detail + 预设快添 + 双凭据表单；凭据轮转如实回执（外部托管 key 报错浮出不清输入、服务端确认成功才清空）、per-preset 键控凭据隔离、草稿指纹纪律（仅提交显式编辑字段，409 保留编辑 + 显式重锚重试）、探测结果绑定配置代际（不匹配即丢弃）、显式清除端点提交显式 null、声明面模型锁定呈现（恒可路由，不给无效勾选）。
- 用量观测：三窗联动（近 24H 滚动窗 | 今日天窗 | 本月月窗——自然窗本地锚注记）+ 余量卡片矩阵 + by_pool/by_model 双独立统计表（严禁混同）+ 异常清单与请求轨迹展开。
- 系统设置：密钥合一管理（签发一次性回显 / 按 id 吊销 / 掩码清单——明文不落浏览器持久层，续 0.1.7 纪律）+ 观测钥匙内存会话（持钥匙观测面自动携带，未持保持降级引导）+ 三协议试验台（Chat/Messages/Responses 免摩擦试验，结果与错误如实呈现）+ 高级折叠诊断。

### 视觉系统：暖炭黑/暖瓷白双主题贯通
- tokens.css 令牌双主题贯通（默认暖炭黑；localStorage + dataset.theme 持久化，侧栏切换）+ 硬编码色清扫 + 标准控件补齐（input/select/switch/drawer Esc 关闭）+ tabular-nums 数字对齐 + 主宽 1280px；CSS 括号平衡机械门随改扩展。

### 观测：metrics 分窗与双独立统计
- `/api/metrics` 增 `day|month` 自然窗（网关本地时区锚：本地午夜/月首 → epoch → UTC ISO cutoff 与存储同轴，跨日/跨月边界单测钉死；既有 1h|7d|24h|all 兼容保留）+ `by_pool` 池聚合（存量 NULL pool_summary 行排除并以 `by_pool_note` 注明口径，不做 (direct) 组）+ `by_model` 物理落点聚合（调用/错误/Token 三桶 / p50 / p95 / TTFT p50）——两表独立统计，同请求下数字可不同，严禁合并视图。

### 能力包目录双平台感知与部署向导宿主自适应
- catalog 增 darwin 原生进程形态合成占位条目（MLX / llama.cpp Metal 形：platforms darwin + 内存预算；实装归 M1 窗口；合成名脱敏）与 linux CUDA 条目区隔标注；控制台默认本机兼容过滤 + 「显示非当前平台」复选。
- 部署向导接宿主画像（device.host_profile）：darwin 突出原生推荐、屏蔽仅 Linux CUDA 的容器框架（不误伤非 CUDA docker 形态）；linux 维持现状 + 适配性标注。

### engines params 结构化参数透传
- 引擎 spec 可选 `params:{ctx_size,batch_size}`（int>0 结构化校验，失败 400 不落半态，走既有 PUT /admin/engines 校验链）+ 启动器 argv 模板占位符 `{ctx}/{batch_size}` 替换（无占位符/无 params → argv 逐字节不变；argv 硬值与 params 并存不碰硬值，本地推理台对硬值并存给「需检查」标注）。

### 安全收口（第四–十三批）
- 观测面共享授权策略（`_telemetry_detail_allowed`）：/api/metrics 双表段、/api/requests 明细、/metrics 模型标签序列、/api/anomalies 与 /api/metrics/providers 同批纳入；policy 非 off 无有效凭据 → `restricted_sections` 差异化降级（非 401，兼容面保留）；差异化响应全部 `Cache-Control: no-store`。
- pool_summary 全链路收口：写入脱敏同规则（requested_model/目标身份同走密文集净化）、读取沿 v1 形白名单三层投影、损坏行 fail-closed 置 null 不透传存储原文、存储 ts 与窗口 cutoff 同轴归一、全历史窗行上限 20000 + truncated 诚实降级。
- 接入片段按目标格式序列化（POSIX shell 单引号 / TOML 基本字符串 / Python repr——三格式往返测试钉死；凭据恒占位符）+ 池段规范映射（剥恰好一层 `fabric-` 前缀，两端契约对齐）。
- 工作台纪律：重启 fail-closed、草稿/凭据/探测代际 CAS 纪律、引擎动作与池段 URL 规范化、安装面 override 拒收；第十三批起 CloudWorkbench 同面终态令——后续同面发现只记账，归收官审计统一复核（已知限制见 ledger「已知限制与设计适配」节）。

### 验收
- console vitest 697 绿（78 文件，含 cssIntegrity 机械门）+ tsc 0 错 + eslint 0 错（2 条既有 react-hooks warning 在案）；gateway pytest 1419 passed + 1 skipped + 45 subtests（版本三镜像钉同值）；product-e2e 全步 PASS（53 PASS 行，含无凭据降级 pin——S3e-2 契约 product 级钉住）；Playwright 四视口×双主题视觉交互门禁归 Mac 接力（验收位 ledger 留空表，视口尺寸按 P-O5-7 与 Mac 钉死）。

## [0.1.21] - 2026-12-12（正式发布） — 2026-12-12（块10 O4 OAuth 与 Provider 余量）

### OAuth 账号池（D2）
- 合规公开 Codex 协议接入：PKCE（RFC 7636 S256）+ Device 授权流（RFC 8628）；账号凭据落 `secrets/oauth/<account_id>.json`（目录 0700、文件 0600，锁内临时件 + 原子 rename，写前 fsync 文件、写后 fsync 目录）。
- 单飞刷新：进程内双检锁 + 距过期 120s 阈值——刷新响应先原子落盘新凭据再启用（写先于用，crash 于轮转窗口不至账号永久失效）；传输型失败（响应未达/5xx/429）凭据原样保留待重试，端点终态拒绝原子落 expired 标记（重新授权即恢复）；异常面已脱敏（只含账号 ID 与异常类型名，不透传上游错误文本）。
- 管理面：`POST /admin/oauth/login`（返回设备码与确认 URL）、`GET /admin/oauth/login/<flow_id>`（轮询授权态，流态收进单飞锁——并发轮询同流恰一次 token 请求）、`GET /admin/oauth/accounts`（掩码清单，绝无 token 明文）、`DELETE /admin/oauth/<account_id>`（注销删档 + 撤销尽力而为）。
- `ATLASFABRIC_OAUTH_ENDPOINTS` 环境变量可整体注入端点组（JSON 对象，端点键 → URL；离线验收/自托管注入点；不设 = 内置常量原样；非法配置 fail-closed 不静默回退）。

### 账号级余量选号与 429 冷却
- 注入层按余量降序选号（余量未知排后、字典序稳定），仅未冷却未过期账号入候选；无号可用回退既有静态 api_key 语义（不制造新错误码；fail-open 回退发射可观测异常账，detail 仅异常类型名）。
- 429 → 账号级冷却账本：TTL 取 Retry-After 原值（无 3600 钳——5h 配额窗语义下超 1h 合法）或缺省 5h 窗，冷却后切号重试一次。既有池冷却语义（端点级双指纹/阶梯熔断）不变，两套冷却各服务各的决策面。

### 余量三层可见（D6）
- 第一层·声明式探针：`cloud_presets.json` 可选 `quota_probe`（请求路径 + 点号字段路径映射 total/used/remaining/currency，`[A-Za-z0-9_.]` 白名单文法禁 dunder/空段——纯字典下钻零 eval 零动态执行）；探针目标出站守卫与既有管理面探针同口径（云元数据地址直接拒绝，零出站尝试）。
- 第一层·Codex 原生窗口：OAuth 账号 5h/周配额窗口查询（经单飞刷新取有效凭据；失败 = 该账号无数据，不误报 0）。
- 第二层·响应头捕获：上游限流响应头白名单入账（`anthropic-ratelimit-*` / `x-ratelimit-*` 两族映射同规范字段、anthropic 族优先；非数值头值丢弃不崩；原始头值不落日志不存状态）。
- 第三层·Provider 用量账本：requests.db v6 增 provider 归属列——启动前 migration_pending → 整代备份 → 顺序迁移，失败 fail-closed 整体回滚（DDL 显式事务）；既有列/读面零破坏（只增列）；备份面排除 `secrets/oauth/`（回退后重新 device 授权即可，备份文件不携带活凭据）。
- 视图：`GET /admin/quota`（60s TTL，探针/窗口/头捕获并位；任一源失败 = 该源无数据）+ `POST /admin/quota/refresh`（强制刷）。

### Provider 用量聚合与预算警戒线
- `GET /api/metrics/providers?window=24h|7d|30d`：按 provider 聚合请求数/Token 三桶/429 计数（SQL 直聚；存量行归 `(unknown)` 组；非法窗口回退 24h）。
- cloud.json provider 级可选 `budget_warning`：窗口 token 观测值越线仅在 metrics 响应标注 `{threshold, observed}`——只标注不熔断。

### 安全收口（S6b 自察四项）
- quota 探针出站守卫（元数据地址拒绝，零出站尝试）；Device 授权流轮询收进单飞锁；选号 fail-open 回退发射既有异常账；upgrade restore 目录树重建逐级显式 0700（中间级不再被 umask 侵蚀）。

### 验收
- e2e 步 35（CI 必跑非 SKIP）：离线合成 OAuth 端点桩（随机端口 device flow/refresh/quota-window）+ 合成限流响应头 + `/admin/quota` 视图与 `/api/metrics/providers` 聚合断言，全程回环不外连；步 28/28b 迁移门禁随 v6 追平。真实 Codex OAuth 登录、真实 provider 探针、预算警戒线实测为手工验收清单（ledger 在案；不入 CI、不入仓、凭据永不落盘仓内）。

## [0.1.20] — 2026-12-11（块9 O3 双硬件工作台）（正式发布）

### 双硬件画像（D7①）
- `/api/gpu` 并入宿主平台画像：Linux→NVIDIA（`nvidia-smi` 型号/显存/利用率）、darwin-arm64→Apple Silicon（芯片型号 + 统一内存压力推算推理可用预算）；工具缺失/解析失败降级 `unknown` 不抛（只读采集零写状态）。
- `engine_domain` 平台化：darwin-arm64 零实例不再折叠引擎域（全新 Mac 同见装机入口）。

### Docker 容器引擎（块5b 收编）
- engines.json 新容器形态 `type:"docker"`：必填 image/port/models、volumes host 绝对路径、`launch` 与 docker 互斥（写侧 400）；旧进程形态 spec 校验与发射行为零改动。
- 容器生命周期：`docker run -d`（-p 端口映射 / --mount 只读挂载 / -e env / --gpus 按 gpu_role）→ classify 按 `af-<engine_id>` 容器名三态（running/stopped/foreign）→ stop = stop + rm → reconcile 孤儿容器收敛；红线 = 只处置 `af-*` 自有容器；docker CLI/daemon 缺失 fail-visible（`docker_unavailable`，不重试不拖垮网关）。
- 发射中途失败以 StartFailed 收场且账本不落半态；no-pull 政策持久化（`pull_policy:"never"`——合成镜像永不外拉公共 registry）。

### catalog 平台门禁与占位镜像通道
- 条目层 `platforms` 字段 + 安装门禁：宿主平台不符拒装 fail-visible（`platform_unsupported`）；目录列表全集可见（跨平台条目按声明标注，门禁在安装面）。
- `synthetic_placeholder` 占位条目无 override 拒装（`catalog_placeholder_requires_override`）；安装请求 `image_override` 通道——真镜像经安装请求注入，公开 catalog 永不写真名/永不回写；部署向导增 docker 条目。

### 原地模型引用
- manifest 声明的宿主权重目录以只读 bind-mount 进容器（`/models/<model-id>`），不复制权重；安装校验路径在场（缺失 fail-closed 带 cause）；卸载不动模型引用。

### 模型池 healthy 联动
- 池候选 local 就绪门 = owned ∧ 非过渡态 ∧ `health=="healthy"`：starting/unhealthy 不吸池流量，池自动落云备用；健康采集走独立节拍（快照读，数据面热路径零逐请求探活）；非默认 `health_url` 引擎探活 healthy 即吸流。直连路径语义不变。

### 生命周期补漏
- switch 回滚捕获面补裸 `OSError`（可执行文件缺失等此前逃逸致已停引擎不回滚）。
- 引擎 spec 新可选 `idle_timeout_s`：空闲到期（无在途请求；零流量自 started_at 起算）自动 stop 全归还资源；到期与手动 stop 同锁同路径，失败记账下轮重试幂等。

### 安全评审收口（八批）
- bind-mount 安全面（root/socket/运行时 socket/系统目录 denylist + realpath 归一 + 发射时重检）、docker 记账语义（在途计数/draining/代际绑定）、健康门 fail-open 闭合（须新鲜 healthy 观测 + 观测代际绑定）等八批逐项处置；延窗家族归并 R-O3-7 待收官审计。

## [0.1.19] — 2026-12-10（正式发布）

### 协议全桥（块8 O2）
- OpenAI Chat→Anthropic `/v1/messages` 反向桥：原生直通短路 + 相邻同角色合并 + thinking 映射 + usage 三桶恒等。
- 无状态 `POST /v1/responses`：input items/扁平 tools 双向映射 + 标准 SSE 事件流；`previous_response_id` 400 fail-closed。
- 官方 openai/anthropic SDK 契约门禁（dev 依赖不进产物）；只读 `atlasfabric connect` 三目标接入片段。

## [0.1.18] — 2026-12-10（正式发布）

### 传输层（D1：纯 Python httpx 供应商化）
- httpx/httpcore/h11/certifi/idna/anyio/sniffio 白名单树随包（逐件 sha256 manifest），构建审计禁 .so/.dylib/.pyd（单 tarball 双平台确定性守门）。
- 四段超时：connect 回环 2.0s/远程 5.0s、write 30s、read 池路径 min(remaining,120)、pool 5s；committed 后帧间 relax max(remaining,300)（A-B2 两段语义保真，pinned httpcore 通道+降级路径）。
- A-B3 安全语义全保真：phase 分类（仅 connect 可重试）、重试集 429/502/503+connect 阶段、截止线逐阻塞点 enforce、弃响应双关、iter_raw 首帧零缓冲逐字节透传。
- 实测裁决：conn-per-request 恢复（keepalive 复用被 e2e 30d 证伪——上游未读请求体即回 429 致脱帧）；Limits 留作并发上限面。

### 池加固（#92 §2.1.2）
- 冷却双指纹：endpoint_fingerprint（engine:/cloud:/profile:）+ target_fingerprint（<endpoint>/<模型>）；404 仅隔离目标 1800s（修复单模型失效连坐封全 provider）；401/403 端点级 60s。
- 阶梯短熔断：连续 2 次连接失败或 3 次 5xx → 15→30→60s（封顶），claim_probe 半开单飞恢复，成功清零；routing/pool_breaker_open 诊断事件。

### 池同端口双入口（#92 §2.1.3）
- POST /pool/<name>/v1/{chat/completions,messages} + GET /pool/<name>/v1/models：<name> 归一 fabric-<name>、无视请求体 model 强制进池、转发改写目标名、记账保留原请求 model。

### D4 对等模型源（#92 §2.2.2）
- profiles∘bindings 进池候选（kind:"profile"，fingerprint=profile:<id> 双指纹衔接）。
- <source>/<model> 显式寻址（local//profile//provider/）；裸名确定性解析：本地就绪引擎 > default_route 远程源 > 字典序首启用源。
- 跨源同名物理模型硬写禁解除（评审 F-3 两处校验器落点点名修改；fabric- 写禁与引擎域唯一保留）。导入路径守卫保守保留（R-O1-4，转后续裁决）。

### 记账安全收口（自动安全评审）
- 可信记账维=解析后物理目标（pool_summary.final_target）；客户端 model 只作净化展示字段（[redacted]/[oversize_model]/[invalid_model]）；/pool 入口 route 列固定模板；畸形 Unicode 有界化。

## [0.1.17] — 2026-12-10（正式发布）

### 冻结基线全量对标（T1：4 域审计，A 类 22 项全闭合；B 类 27 项挂 0.1.18+ 队列）

**观测与计账**
- 计账 tokens 口径对齐基线：Anthropic 协议 tokens_in = input + cache_read + cache_creation（cache_creation 不再全链丢弃），跨协议统一总量口径。
- SSE usage 采集改按字段 max-not-sum、零值/缺失不覆盖（分片/重复 usage 块不再把已计 tokens 打回小值/0）。
- TTFT 改首个内容 delta 语义（IF v6.1 同构）；非流式响应不记 TTFT。

**池转发语义**
- 传输超时两段传导：池路径剩余预算下传 socket 超时（替换固定 610s，不再可超 deadline 十倍）；committed 后独立 idle（max(remaining, 300)），长推理静默不截断已提交流。
- Retry-After 双形解析（整数秒 + HTTP-date）+ 0..3600 钳制；`1*DIGIT` 任意精度解析（天文数字串不再 fail-open 折默认等待）。
- 池 400 能力不匹配（error.code）→ 切下一候选不冷却（incompatible 信号接线，R4 设计落地）。
- 云 anthropic base 双约定（尾 /v1 → /messages；裸 base → /v1/messages；探针同构）。
- 池错误信封按入站协议成形（Anthropic/OpenAI 分形）+ 503 附 Retry-After:10；no_compatible_target 归位 400。
- max_attempts < 候选数自动扩展有效槽位 + config/warning 诊断事件（fabric-max 事故同构）。

**引擎生命周期**
- 切换转移表对齐基线：exclusive→shared/none、shared→exclusive → 409 invalid_gpu_transition（指引先显式 idle），不再静默换血。
- 就绪门升级 HTTP healthy：端口监听不再即提交；ready_timeout 超时走既有回滚（start 清账本 / switch 回拉旧引擎）。stub 契约扩展 unhealthy mode（监听但不 200）。
- launch.env 保护键 fail-closed：PATH/HOME/CUDA_VISIBLE_DEVICES、NPU 可见性、LD_* 前缀等覆盖 → 400 逐列拒绝。
- 启动秒退快失败：StartFailed 携日志尾（20 行/2000 字符）。
- 引擎声明可选 `health_url`（探活端点可指定；request-target 完整校验，重定向拒随，探测预算钳 ready_timeout 剩余）。
- 并发切换只启动一次（A08 矩阵补齐，回归钉）。

**能力包准入（三维化）**
- platforms 平台维：catalog/manifest 声明平台白名单（linux-nvidia/linux-cpu/darwin-arm）三态判定——不匹配 409 platform_mismatch（先于任何状态写入）；本机事实不足 409 platform_unverified；无声明降级放行 + 告警事件（B5-14 处置）。
- 参数门仅施于 llm/vl 能力型；默认 4B 可达（[1, 65536]）。
- 内存门 fail-closed：manifest 必带 peak_memory_mb；可用预算 = 物理总内存 − 保留（有界探测，失败拒绝）。

**云转发与直路**
- 云出站显式 User-Agent（IF 实证缺 UA 被边缘 CDN 封禁）。
- 直路云分支同目标重试 + 指数退避（429/502/503 + connect 阶段失败，3 次 0.5/1/2s；pre-response 截止窗 + MAX_RETRY_WAIT_S 双线、终态 429 规范 Retry-After 保留、逐尝试记账——安全评审四轮收口）。

**存储与记账**
- 请求账 model 列记物理目标 + provider 形态（池逻辑名由 upstream=pool: 承载）；by_model 聚合与冷却归因对齐基线。
- upgrade.MANAGED_STORES 补 config/pools.json（整代备份/回退不再漏池域，混代防）。

**工程与交付**
- API 契约快照内化：api-spec/ 入仓（IF 契约分支 6e72775 + AF 精化），gen:api 去相邻 IF 依赖；CI 增 api-contract drift check（再生 diff --exit-code）。
- console 测试隔离：test-setup 全局 afterEach 复位兜底 + 存在性探针。
- 块1–5a 回归矩阵进 CI 常驻（product-e2e job；A08 并发切换钉）。
- 双端同制品回退演练 0.1.16→0.1.15 全绿（17/0，已发布制品 sha 实证）。
- 依赖审计：生产 0 漏洞；dev 链 3 条豁免（vitest 5 升级挂 0.1.18+）。

## [0.1.16] — 2026-12-09（正式发布）

### 块5a 生命周期硬化（stub 异常路径钉死）

**网关**
- reconcile 收敛孤儿卸载：网关重启后 stage=removing 无 worker 的记录（数据面永久 503 pack_uninstalling）→ 停-if-owned、snap 相同摘声明、收敛 removed；声明被外部改 → 收敛 failed 保留现场（与卸载器同一所有权守卫）。
- 配置变更不自动重启语义显式化：PUT /admin/engines 改 owned 引擎声明 → 漂移诊断事件（config info：声明与运行态漂移，重启前按旧进程实发）；引擎生命周期操作与配置写分离（A08 对齐）。
- 生命周期异常路径回归钉：switch 失败自动回滚（rollback 清单 + 旧引擎重拉 owned + 互斥清空）、目标 foreign 短路不停自有、start 失败账本无残留、probe_health//api/engines 两方同源、E7 removing 窗口、failed 重装恢复。

## [0.1.15] — 2026-12-09（正式发布）

### 块4 独立模型池（fabric-* 数据面 + 管理面 + 控制台）

**网关**
- pools.json 独立配置域（CAS 复用 config 写路径，0600；validate_pools 严格类型——拒 bool/字符串强转、legacy priority 归一、候选 id 跨池全局唯一、空候选强制 disabled、未知字段 round-trip）。
- 管理面五端点：GET/PUT /admin/pools（全保真+revision+版本代/409 零写入/400 issues）、/admin/pools/validate（只验不写）、/admin/pools/dry-run（零副差别名；管理面未知名 404）、/admin/pools/status（双协议决策表）、/admin/pools/catalog（候选选择源，无凭据无端点）。
- 数据面：fabric-* 请求进池分支（先于 engine/upstream/cloud 三级；unknown_pool 400 为唯一数据面行为变化——偏离 IF 404 契约已记账）；选择器逐候选排除原因可诊断（location/可服务性/冷却/first_only 截断）；动作表转发（连接失败切 / 429 Retry-After 同目标重试 ≤1 后切 / 5xx 重试 1 次后切 / 401·403 冷却+切 / 400·404·422·501 终止不回落 / committed 永不重放 / 预算 ≤2×max_attempts / deadline 硬上限）；local 候选接 mgr 运行态（classify owned 且非 switching/sleeping/removing）。
- 版本令牌追加 pools 代（无池恒 -o0）；integrity 六域；requestlog v5 增 pool_summary 列；/api/requests 透出。
- /v1/models 四源合并（engines 声明 + profiles 有效视图 + cloud 启用模型 + 启用池名）+ 每项可服务协议（桥语义计入）；发现面不入请求账。
- 写路径守卫：跨 profile 同名模型与 fabric- 前缀占用 fail-closed（三条管理写路径 + 导入 apply，overwrite 不旁路）。

**控制台**
- 模型池编辑页（features/pools）：池卡（候选序/开关/策略/预算）+ catalog 候选编辑 + dry-run 双协议预览 + 409 冲突横幅；af- 前缀查询键走块2 同步层。

**e2e**
- product-e2e 步骤 30：双 stub 建池 → dry-run 与实发落点显式相等 → 调序命中新序（代令牌驱动）→ 杀首选（priority_failover 按序切 / first_only 不改投计数证）→ 429 Retry-After 同目标重试后切 → 400 终止不回落 → 409 竞争零写入。

## [0.1.14] — 2026-12-09（正式发布）

### 块3 评审修复批（Mac 独立评审 I-1/I-2 + Minor 处置）

**网关**
- I-1 直通流完成判定：OpenAI 兼容流出现 choices[].finish_reason 即协议终态（与桥接 _finish_seen 同判据）——合规上游发完 finish_reason 即关闭时不再误记 premature_eof；[DONE]/finish_reason/message_stop 皆无仍如实记提前 EOF。多 choice 流须全部 observed choice 均已 finish 方记终态，完成态按当前流即时计算（后到 choice 未完成不沿用既有完成态）；形状含糊（多 choice 缺 index / 显隐混用）或 choice 数超限的流回落仅认 [DONE]/message_stop 哨兵（安全评审两轮：终态捷径不得掩盖截断）。
- I-2 采集行上限对齐桥接（1MiB）：read1 使分片到达成常态，64KiB 上限会误伤跨片合法大行（误报 sse_line_overflow 且丢 usage）；超限未完成行仍整体放弃并 fail-closed，不以完成态压制（两轮安全评审防线不变）。
- M-2 cloud_path 单点定义于 config.py（cloud 模块导入复用，引用面不变）。

**控制台**
- M-1 路由页健康徽标注释与块3 T5 交付行为对齐（维护动作对非 ok 态开放）。

## [0.1.13] — 2026-12-08（正式发布）

### 块3 网关正确性

**流式转发与账本**
- 首帧早于结束：上游字节迭代改单次读取（read1）——close-delimited 响应的小首帧即刻交付，不再等满缓冲/EOF（TTFT 随之可信）。
- 流内失败记账一条：带内错误帧（event:error / data.error / Anthropic type:error）、透传无协议终态收尾（premature_eof）、桥接截断（stream_truncated）均入账，保留已发 HTTP 状态与已观测用量；一次请求一条失败记录；首个下游字节后不重放（恰一次上游连接钉住）。
- 扫描器安全加固（两轮自动评审处置）：空 data 行不置完成态（不得掩盖截断）；完整行按完整文法增量消费（上限只约束未完成行）；超限未完成行整体放弃并 fail-closed 记账（sse_line_overflow）——无第二弱文法、无跨丢弃界漏检。
- 包装响应 token 口径一致：parse_usage 按 openai_to_anthropic 同规则解 {"data":{…}} 信封（顶层优先）。

**单目标解析与维护**
- 短名与别名转发同一规范 ID：别名指向 spec 短名时规范化为 model_id（记账保留客户端请求名）。
- 控制台坏节点维护解锁：down/unbound/pending 行编辑与停用可用（「允许维护」≠「允许接流」）。

**测试基建**
- 网关 pytest（无 GPU 核心用例）纳入 CI 必过门禁。
- product-e2e Mac 可移植：wc -l 输出规范化 ×3；28b 运行时目录按平台推导。
- 行内 provider 测试徽标绑配置指纹（改配置后旧「通过」不沿用，存量 fail-closed）。
- cloud 域接入完整性诊断（版本端点 integrity + 设置页诊断卡）。

## [0.1.12] — 2026-12-08（正式发布）

### 块2 WebUI 同步与编辑安全

**版本同步层（统一服务端版本源）**
- App 级单一版本轮询（`GET /admin/config/version`，2s——「另一标签页 5 秒内显示变更」验收预算内）；版本代变更（同代前移或实例更换=重启/回滚）自动失效各页投影缓存，各页不再自建 5s 数据轮询（路由/模型页已切换，UsagePage 15s 非配置投影保留）。
- 恢复焦点/网络重连立即对账（仅版本查询开启 focus 重取，全局 K1 裁决不翻案）；版本源离线 → 各页「数据可能已过期」标旧，恢复后自动追平。

**编辑安全**
- 编辑中代变更 → 路由页横幅提示「配置已在别处更新」：只提示冲突、保留输入、禁止盲目重存（保存仍按块1 快照/CAS 兜底）。
- 保存回执绑代校验：提交回执的代落后于最新代（他人已再提交）→ 诚实提示「已保存，但配置已有新变更」并按最新代刷新，不静默把旧代回执当新鲜态。
- 失败分支透出服务端回执（Mac 评审 S-4）：503 partial_commit_rollback_failed 的 message 与 rollback current 到 UI，不再只给 statusText。

**设置/云端页投影**
- 设置页新增「配置完整性」诊断卡：逐域 ok/unknown/external_versioned/external_unversioned/corrupted 呈现，坏候选/损坏域指名并给修复入口（块1 T8「界面标出失败域与修复入口」承诺落地）。
- 云端页过期修复：别名保存成功即失效重取（不离页即见新值）；连接测试绑发起时输入快照——在途改输入，迟到响应不放行（结果作废并提示重新测试），门禁保持关闭。

**e2e 与质量**
- product-e2e 步骤 29：双编辑者同代竞争（A 成功/B 旧代 409 零写入携 current）、外部坏候选 integrity 回路（external_unversioned → 同代修复 → ok）、重启重取基线（实例更换/令牌更换）、version 端点字段白名单无秘密。
- console vitest 全绿（+新 T1–T6 用例）、tsc/eslint 0 错；网关镜像版本测试随 0.1.12 版本位。

## [0.1.11] — 2026-12-08（正式发布）

### 配置提交及生效（完成路线图块1）

**组合提交与有效代一致性**
- 新增 `PUT /admin/config` 组合提交：路由 profile + binding + 凭据一次受校验提交（出现的域全量替换，`expected` 按域 CAS、子集语义）；校验阶段零写入——第二域校验失败或提交中断不留半代，重试不产生重复 ID；写序 profiles→bindings→keys（凭据发布域最后落笔），keys 冲突回滚已写域（回滚再被外部抢先 → 503 显性半代回执）。旧单域 PUT 语义不变；profiles 删除须先摘 binding（或改组合提交同代完成）。
- 有效代一致性：数据面鉴权与路由、管理读均与提交互斥同锁——保存后首个新请求即命中新端点/新凭据，旧在途请求不换目标；实例标识每进程唯一，重启/回滚后按「实例 + 版本」重取基线，不比较单调数字；版本令牌 `cfg-<inst>-p<rev>-b<rev>-k<rev>`（不含秘密）+ `GET /admin/config/version` 轻量轮询端点。
- 外部直改识别：每次 CAS 写落 `config/.integrity.json` 写基线；版本端点增 `integrity` 逐域诊断（ok/unknown/external_versioned/external_unversioned/corrupted）——带版本外部改动可识别不阻断；坏候选（内容变、revision 未变）的组合提交被拒并指名修复路径（同代提交该域重建基线）；损坏域诊断面不 500（revisions 该域 null + degraded 令牌）。

**控制台**
- 设置页密钥契约修复（真实脱敏 GET 形状）：列表只显示 `{id, ref, name, created_at}`，不崩溃、不回显既有秘密；新增密钥改为服务端生成意图写（`POST /admin/security/keys`，明文仅响应一次性回显），吊销走 `POST /admin/security/keys/revoke`；设置保存不再把脱敏列表重组为全量 PUT。
- 路由页编辑快照扩展到 binding：旧草稿不再覆盖他人较新提交（保存走组合提交，409 冲突与 400 问题直出）。
- 健康三态区分：未探测 = 「待探测」徽标（不再冒充已测失败）；`/api/status` 增 `health_probe` 节拍回执（间隔与热改限制标明）。

**引擎与文档**
- 引擎声明语义：运行中只改声明不改变运行进程——数据面新请求按新声明寻址（声明端口无人持有 → 503 engine_unavailable），显式重部署后应用；stop 按账本归属杀进程（声明被改后不再孤儿化运行引擎）；卸载窗内声明被并发改动 → 409 + 保留新声明可重试。
- 七域（profiles/bindings/keys/security/health/engines/cloud）读写者与生效矩阵文档：`docs/architecture/config-domain-effect-matrix.md`。

### 质量
- 网关 600 全绿（新增组合提交/同代竞争/外部变更/引擎声明等）；控制台 vitest 568 全绿 + `tsc --noEmit`/`eslint` 0 错。

## [0.1.10] — 2026-12-08（正式发布）

### 安全加固（发布门禁与终审遗留三件）

**启动器与数据面权限收紧**
- 启动器全新 root 解包链 0700：`ensureRuntime` 独创 `root/runtime/<rt>` 时落 0700（此前 umask 下 0755；既有 root 存量不回溯，与 0.1.9 发布门禁根权限裁定一致）。
- `requests.db` 文件本体 0600：sqlite 以 umask 落 0644，现 `RequestLog` 打开后即收紧（幂等，既有库二次打开自愈，写入后不回退）；`RequestLog` 自建父目录兜底 0700。`data/` 目录层 0.1.8 已 0700，此为纵深防御。

**工程**
- 网关运行环境声明 `pyproject.toml`：`requires-python >=3.11`、dev 组 `pytest>=9,<10`、`testpaths`——双机 pytest runner 的单一声明点（Mac 侧不再借 InferFabric/.venv）。

### 质量
- bin 测试 8/8（新增 fresh-root 0700 链断言）；网关新增 `RequestLogPermsTest` 2 项（0600 落盘 + 存量自愈）。

## [0.1.9] — 2026-12-08（正式发布）

### 新增（A3 配置分层：存储三域拆分 + 管理面分层 CAS + 零起点脚手架 + 配置对比 CLI）

**存储拆分（0.1.7 单文件 → 三域分层）**
- 0.1.7 单文件 `upstreams.json` 首启持锁自动拆分为 `profiles.json` + `bindings.json` + 凭据槽位 `secrets/keys/<id>`（原文件改 `.bak` 保留，回滚即恢复 `.bak`）；keys 值外移槽位文件（存储形 digest，写路径仍收 payload 形，0.1.7 载荷与调用原样兼容）。

**管理面分层 CAS**
- `/admin/profiles` `/admin/bindings` `/admin/keys` 独立 revision 全量替换（冲突 409）；跨域写串行化 + 凭据槽位写后置（先双 CAS 后落槽，冲突不碰活跃凭据）；导入器 overwrite 保留管理员态（enabled/ingress/source/note）、既有 unbound 档案不拦无关导入。

**零起点脚手架**
- `atlasfabric init`：包内 config_templates 模板建 profiles/bindings/keys/health.json（已有配置/旧存储/锁占用 fail-closed exit 5/4，文件 0600、目录 0700）；`atlasfabric config --help` 离线配置参考。

**配置对比 CLI（用户第三批裁决 §A3）**
- `atlasfabric config export`：跨端脱敏导出——profiles 明文可携、bindings 只出形状、keys/secrets 只出 sha256[:16] 指纹；`--out` 落盘 O_NOFOLLOW 拒符号链接 + 恒 0600（不可写 exit 2）。
- `atlasfabric config diff`：本机 vs 当前 schema/模板升级漂移；`--against` 他端导出对比；exit 0（一致）/1（漂移）。

**桥接与安全加固**
- 上游回显凭据的错误 message 出站前按已知凭据集 `[redacted]`（JSON 错误信封 + SSE `event:error` 帧）。
- 数据面拒收含重复 JSON 成员名的请求体（400 `duplicate_json`，堵模型选择子差分绕过）。
- 引擎域导入回环判定含 anthropic 端点；导入确认表呈现决策字段（分类/导入后开关/anthropic 声明）+ 来源机器标注随 apply 提交；预览 enabled 如实报告落盘后状态。

**观测面**
- `engine_domain` 能力改宿主语义（Linux 宿主零实例即见装机向导）；`/api/status` GPU 探测 TTL 缓存 + 0.5s 短预算（launcher 1s 窗口内必答）；健康探测一拍内到期条目并行（墙钟 ≈ 最慢单探）。

### 质量
- 网关套件 578 项全绿（+141：分层 CAS/脚手架/CLI/导入适配/升级回滚，含安全评审 #10/#12 修复回归）；控制台 vitest 566 项 + tsc + eslint 全绿（+21）；bin 门禁 12/12（直通源码姿态）；双机验收 vince-pc（Linux）× Mac（darwin-arm）终验通过，无 finding。

## [0.1.8] — 2026-12-07（正式发布）

### 新增（④ 数据面收尾：导入第二批 + 升级回滚演练）

**观测数据域导入（`domain=observability`）**
- `/admin/import/preview|apply` 增 `domain` 三路分发（缺省 `config`，0.1.6 载荷与调用原样兼容）：观测域读取 IF 根 `request_log.db`（请求日志 + 设备/GPU 功耗表）与 `token-stats.json`，转换为聚合元数据台账 `data/import_observability.json`——**metadata-only**：只入行数/时间范围/按模型 token 聚合（≤200 模型）/密钥元数据，绝不复制原始行进 AF 根。
- `security.db` 纳入观测域随转换导入迁移（2026-12-04 用户裁定）：密钥按元数据转换（count/migratable=false），**keys 域绝不写入**不变。
- 同源指纹重复导入 noop（无副本）；预览指纹绑内容摘要（同 size/mtime 内容替换可检出）；源成员符号链接拒收、8GiB 快照上限 + JSON 成员独立 64MiB 上限、聚合输入界（模型名 ≤256 字符）三重 fail-closed。

**已装能力包清单导入域（`domain=packs`）**
- 导入 IF 根 `packs/state.json` 已装清单为台账 `data/import_packs.json`：包 id/版本/状态（徽章）/安装时间/失败诊断（≤200 字符）/GPU 归属 + AF catalog 比对 guidance（在册可重复安装对齐 / 不在册仅记录不重复安装）。**不搬权重、不复制 runtime、不写 engines.json/keys**。

**升级/回滚演练机件（`upgrade.py`）**
- 整代备份：受管存储（config 五件 + `requests.db` 含 `-wal` 成对副本 + `packs-state.json`）镜像到 `data/backups/pre-upgrade-<UTC>-schema<N>`，私有 0700 tmpdir 原子改名落盘，库损坏照常字节级备份；`restore_data_root` 整代回退。
- 启动钩子 fail-closed：旧 schema `requests.db` 在打开迁移前先整代备份，备份失败即启动失败；库损坏保守视为待迁移；**未来 schema 版本绝不降级、不做迁移动作**。
- `migration_pending`/`ensure_backup` 供启动器与运维复用；产品 e2e 步骤 28 演练旧库（user_version=0）重启 → 备份一代 → 现库 v4 + 原行保留。

**控制台**
- 设置页导入卡三域分段选择（配置/观测数据/已装能力包，`aria-pressed` 分段钮）：域切换即作废既有预览与裁决（I7 同型失效）；观测域渲染聚合摘要（行数/时间范围/按模型 token/密钥元数据/partial 提示），包域渲染包清单（状态徽章）+ catalog guidance；确认按钮三域共用，观测/包域无冲突分支（不渲染覆盖导入），verdict 域文案。

### 质量
- 网关套件 450 项全绿（导入第二批 + 升级机件，含安全评审 R1–R3 与终审修复回归：快照读完重读一致性、symlink 拒收扩展至 `-wal`/packs 父目录、security.db blob 封顶与解析转 400、packs 行校验、状态写孤儿 tmp、只读探针 mode=ro URI、manifest 驱动整代回退含缺席成员清除）；控制台 545 项 vitest + 构建绿（含 `request_log` 可空渲染与域切换竞态守卫）；产品 e2e 33 步全绿（RED 取证于 0.1.7 制品——失败点 26a；含 28b 打包态 `restore_data_root` 回滚演练）。

## [0.1.7] — 2026-12-07（正式发布）

### 修复（鉴权兼容补丁）

- 数据面鉴权（`/v1/messages`、`/v1/chat/completions`）支持 `x-api-key` 入站头（Anthropic SDK / Claude Code 的 `ANTHROPIC_API_KEY`）：与 Bearer 同一钥匙库、同一校验与审计逻辑。根因（Mac 0.1.6 实测）：前门鉴权仅支持 `Authorization: Bearer`，`x-api-key` 单头一律 401 `invalid_api_key`。
- 头优先级契约：`Authorization` 在场（任何形态）→ 仅 Bearer 形有效，失败不回落 `x-api-key`；`Authorization` 缺席 → 取首个 `x-api-key` 值为唯一候选；双头并存只选 Bearer 并审计其身份；重复头取首值、不遍历候选；空 `x-api-key` ≡ 缺失。
- `policy=off` 放行语义不变：仍免密推理，审计记所选头命中（无命中为 null），不因该头开启鉴权。
- 出站鉴权不变：bridge/OpenAI 转发 Bearer、native Anthropic 转发上游 `x-api-key`，均为上游自身 key；客户入站 key 绝不外发（双合成 key 隔离断言）。
- 产品 e2e 步骤 24 新增 24d（x-api-key 单头 → 完整 Anthropic 信封；24a–c Bearer 三态保留）；网关套件 381→390（新增 9 项：桥端到端 2 + 头优先级契约 7）。

## [0.1.6] — 2026-12-06（正式发布）

### 新增（③-5：协议转换桥 + 显式导入首批）

**协议转换桥（CC-Switch 语义基线）**
- `/v1/messages`（Anthropic 形）→ OpenAI-only 后端（engine/upstream）双向转换：请求（billing-header 首行剥离、system 数组合一、tool_use/tool_result 映射、thinking 标签内联块、tool_choice 映射、o 系 `max_completion_tokens`、`stream_options.include_usage` 注入）；响应（`{"data":{choices}}` 解包、reasoning_content→thinking、finish_reason 映射、usage 三桶恒等）；SSE 事件机（message_start/content_block_*/message_delta/message_stop，usage 记账吃上游原始 chunk）。
- 语义基线为 2026-12-06 用户裁决：弃 IF `anthropic_translate.py` 旧语义，移植 CC-Switch（farion1231/cc-switch）成熟方案并做本地适配——`[DONE]` 终态未见 finish_reason 时合成 end_turn 收尾（Anthropic 客户端需要 stop_reason）。
- per-后端 `anthropic_native` 声明（缺省 false=转换；true=verbatim 直通 x-api-key + anthropic-version）；cloud 路由不进桥（per-protocol base 即显式协议声明）；错误统一 Anthropic error 信封（401/403/429/4xx 映射）。

**显式导入首批（IF 配置根 → AF）**
- `POST /admin/import/preview|apply`：IF `cloud_provider.yaml` + `security.db` 只读快照预览（不含密钥值）→ 显式确认 → CAS 写入 upstreams；同源指纹重复导入 noop（无副本）。
- 适配规则：IF `openai_base` 含 `/v1` 自动剥离（AF base_url 约定）；`enabled_models` 空回退 models 字典键；鉴权域如实不可迁移（IF security.db 仅存 digest，keys 域绝不写入）。
- 冲突语义：同名 upstream 内容不同须显式 overwrite（409 清单呈现）；引擎模型冲突 fail-closed，overwrite 永不可旁路；源不可解析拒写入。
- 控制台设置页「配置导入」卡：路径输入 → 预览表（候选/冲突/密钥不可迁移提示）→ 确认导入 → 结果文案；409 冲突不自动重试。

### 质量
- 网关 381 项单测/集成全绿（桥 67、导入 44，含终审修复通道 45 项新增）；控制台 538 项 vitest + tsc 全绿；产品 e2e 步骤 24（桥三态：非流式转换/流式事件序/native 直通）与步骤 25（导入五验：预览/确认门/写入/noop）纳入双端验收链。

## [0.1.5] — 2026-12-06（正式发布）

### 新增（③-4 四块：云端 / 安全深化 / 能力包 / 部署向导）

**云端（P1）**
- 云端配置域 `/admin/cloud/*`（10 路径 11 操作）：9 家预设（包内 `cloud_presets.json`，用户可覆盖）、CAS 修订写入、secret dotenv 0600、per-provider 配置指纹、floor 模型、别名校验、resolve（别名→spec 短名→精确）与探针。
- 第三路由类（engine→upstream→cloud）：云端转发按端点后缀拼接（修复 /v1 双前缀）；别名命中记账原名；provider 删除即 404 no_route，不静默回退。

**安全深化（P2）**
- `security.json` 策略域两态 `all|off`（null≡all fail-closed）+ `/admin/security/{status,enable,keys,keys/revoke}`；生成 key `sk-af-` 前缀、明文一次性返回 + `Cache-Control: no-store`。
- keys 条目扩展 name/expires_at/enabled（旧形态兼容）；数据面 401 原因细分（缺失/停用/过期/过期时间非法 fail-closed）入异常账；请求日志 v4 新增 `key_name` 审计列（name 优先回落 id；身份不可识别的 401 行为 NULL，已知 key 被拒的 401 照记身份；明文永不落盘）。

**能力包（P3）**
- packs 域：manifest 严格子集解析（未知键逐层拒绝）、内置目录 fail-closed、状态机 `data/packs-state.json`（preflight→preparing_runtime→writing_config→installed，失败落 failed 自解释行）、准入策略 [1024,65536]。
- `/admin/packs/*` 六端点：install 202 + 后台装配——桥 = engines.json CAS 写入（数据面零新路由），模型冲突 fail-closed；卸载安全默认（未确认 409）；卸载在途数据面 503 `pack_uninstalling`；removed 后可重装。
- 演示包 `llm.stub-echo`（stdlib 桩引擎）随产品发布，装载即端到端验证能力包全生命周期。
- 控制台能力包页实装（目录/策略/状态/安装/卸载确认）。

**部署向导（P4）**
- `GET /admin/deploy/options`（AF 适配：engines 三框架恒列，available 由 engines.json 声明派生，不做二进制探测收窄；deployment_modes 仅 packs-catalog——GGUF 下载链路与 local-dir 本版本全裁，UI 不开走不通的通道）。
- `GET /admin/deploy/search`（ModelScope 代理：transport 注入、5s 超时、单行垃圾跳过、invalid_request→400 / search_failed→502、no-store）。
- 控制台：向导路由挂载 WizardPanel（options 不可达明示 fail-closed），能力包页「部署向导」入口成活（packs→wizard→packs 深链闭环）；次级区「建设中」徽章全撤（五路由皆真实页）。

### 质量
- gateway 套件 270/270、console 530/530 + tsc + lint、PRODUCT-E2E 23 步（新增步骤 22 能力包全生命周期、步骤 23 向导契约）。
- 发布前 fresh-context 终审裁决 NO → 单轮 TDD 修复通道：4 Critical（换域凭据闸门/包桥所有权/secrets 强化/本机写守卫）+ 7 Important 全部 RED→GREEN 修复，Minor 入账不扩线；gateway 套件 238→270（+32 终审回归测）。

## [0.1.4] — 2026-12-05（正式发布）

### 新增（③-3 观测块）
- 异常事件：AnomalyCollector 环形缓冲（最近 500 条、纯内存）+ `GET /api/anomalies`（since/limit/category/severity 过滤）；错误信封全发射点映射（401→auth、404 no_route→routing、502→model、503 switching/foreign/sleeping/unavailable→routing、409 并发冲突→config、引擎连续 5 次健康失败→model/error）；事件只含元数据，无请求体无密钥。
- 指标聚合：`GET /api/metrics?window=1h|24h|7d|all`（AF 自有请求日志窗口聚合：totals/by_model 分位数/by_status；非法窗口回退 24h；空窗口零值结构）。
- Prometheus 文本：`GET /metrics`（requests/duration/tokens/anomalies/engines_owned/build_info 指标族，0.0.4 格式，标签转义）。
- token/TTFT 采集：OpenAI/Anthropic 双协议非流式 usage 解析 + SSE 旁路扫描（跨 chunk 拼接、透传字节零改动）；请求日志新增 ttft_ms/tokens_in/tokens_in_cached/tokens_out 列（schema v2 迁移，旧行保留 NULL 不伪造）。
- 控制台：用量页实装（窗口切换 + KPI + 按模型分位表 + 状态分布；空窗口「暂无数据」不画 0）；状态页异常事件表与近 1 小时指标块实装（占位退场）。

### 改进（架构增量改造）
- 构建确定性：候选包打包改为确定性 ustar 重打（条目排序、mtime/uid/gid 固定、gzip 无时间戳）——同内容构建 sha256 一致，本地复建可与 release 原件逐字节比对（0.1.3 工程注记① 闭环）；VERSION 元数据移除无消费方的 built_at。
- 观测面独立模块 observability.py（采集/异常/聚合/导出），server.py 不再承载观测逻辑。
- 请求日志 schema 版本化（PRAGMA user_version 有序迁移），为 ④ 导入与后续演进预留。

## [0.1.3] — 2026-12-05（正式发布）

### 新增（③-2 引擎生命周期块）
- 引擎配置域 `/admin/engines`：CAS 修订写入、形态校验（argv/env/端口/ready_timeout 类型化）、引擎间与引擎↔上游模型冲突 fail-closed（`model_conflict` 400）、引擎端口冲突、损坏配置拒启动；引擎 id 保留字 `idle` 拒绝（switch 逃生）。
- 引擎生命周期管理：三类归属判定（owned/foreign/stopped，账本 PID + 端口归属双证）；`start/stop/sleep/wake/adopt` 动作；`switch` 独占换血（先停后起 + 失败回滚旧引擎 + 已运行目标 `already_active` + `idle` 逃生）；`_LifecycleMutex` 非阻塞互斥——切换进行中并发操作显式 `409 concurrent_switch`，`idle` 逃生保留。
- Switch Guard：切换期间非目标模型推理请求 `503 switching` + `Retry-After: 30`。
- 数据面引擎路由：owned 引擎直连转发；stopped/foreign/sleeping 分别 `503 engine_unavailable/engine_foreign/engine_sleeping`，外部持有引擎零信号（只读，不探测、不写入）。
- GPU 视图 `/api/gpu`：模式由 AF 自有引擎派生（idle/exclusive/shared）+ 独立 `nvidia-smi` 读数 + 外部占用提示；不采信外部进程归属。
- 降级运维 `/admin/ops/reconcile|reset`：仅 AF 自有范围（reconcile 对账确认、reset 停自有引擎）；显式不含 CUDA 清理与外部进程处置。
- 控制台：状态页新增引擎生命周期块（归属/健康/动作按钮 + sleeping/切换提示）、GPU 块（模式/显存/槽位）、运维块（reconcile/reset，含降级边界说明）；模型目录并入引擎来源（来源列：引擎/上游）。
- 引擎失败仅置错误标记（连续 5 次健康失败），无自动重启 watchdog；adopt 为显式人工交接端点。

### 质量
- fresh-context 终审 FIX-FIRST → 4 项 Important（读路径副作用、switch 外部/已运行目标、切换互斥）全部 TDD 修复（RED→GREEN），gateway 套件 82/82、PRODUCT-E2E 14/14、NVIDIA 真机签收（RTX 5090 D，ollama llama3.2 实机链）。

## [0.1.2] — 2026-12-04（正式发布）

0.1.2-rc.1 候选经 Mac e2e 14/14、NVIDIA 真机签收（vince-pc 11 步 PASS）、fresh-context 评审 SHIP 后，按同内容转正（仅版本戳与新增 repository 字段差异，字段为 npm provenance 所需）。本次发布经一次性 GitHub Actions run（`.github/workflows/publish.yml`）对已验收 tgz 原件执行 `npm publish --provenance`，SHA256 链不断（§6⑥ 纪律）。

## [0.1.2-rc.1] — 2026-12-04

### 新增（③-1 控制台首批）
- 新栈导航壳：六区侧边栏（状态/模型/请求/用量/路由/配置，对齐 .47 dashboard 能力对照）+ hash 深链路由 + 次级区显式「建设中」徽标。
- 首批 4 页：状态（块级建设中语义）、模型目录、请求日志、路由 CAS 管理闭环（409 显式冲突呈现）。
- 配置页：连接信息 + 访问密钥 CAS 管理（掩码渲染）+ 请求试验台；用量整页建设中（阶段③-3）。
- 网关零改动；未迁能力不以旧网关或 mock 冒充。

## [0.1.1-rc.2] — 2026-12-04（候选，未发布）

### 修复（0.1.1 发布缺陷回溯，正式修复随 0.1.2）
- 网关 `GET /` 伺服单文件控制台——0.1.1 的 `start` 打印 console_url 但路由缺失，控制台 404；e2e 步骤 3 已补 `GET /` 断言防复发。
- vendored 网关 `__version__` 改为构建时从 package.json 派生并纳入审计——0.1.1 运行时显示陈旧版本串 `0.1.1rc1`。

## [0.1.1] — 2026-12-04（正式首发）

rc.1 候选经双平台（macOS arm64 / Ubuntu x64）同一制品 e2e 验收与终审修复后，按同内容转正发布。

### 新增（第一条端到端纵切，行为基线 = InferFabric v7.12.47）
- `atlasfabric start/status/stop/doctor`——零依赖 Node 启动器：平台运行时选择、单实例锁、健康轮询、端口占用明确报错（不改号）。
- 随包网关（stdlib-only Python 3.11）：管理 API（上游/密钥 CAS 修订）、双协议推理代理（`/v1/chat/completions`、`/v1/messages`，SSE 流式透传）、请求日志（SQLite，无请求体/无密钥）、单文件控制台同源伺服。
- 产品控制台页：状态卡、上游管理（CAS 编辑 + 冲突提示）、请求试验台。
- 数据根 `~/.atlasfabric/`（`ATLASFABRIC_HOME` 可覆盖）；显式忽略旧 InferFabric 环境变量；安装不启动服务、不导入配置。
- 双平台运行时（darwin-arm64 / linux-x64）装配与单一 tarball 打包（`scripts/build-product.mjs`，白名单审计）。
- Mac/Ubuntu 同一制品 e2e 验收 harness（隔离 HOME/prefix/端口）。

# SDD ledger — plan: 块12 O6 桌面托盘伴侣（0.1.23；接块11 O5 ledger）

设计状态：**草案 v1（2026-12-12，vince-pc 执笔；规划原文=gateway-pool-ux-optimization.md §3.7（随 #102 落 main）；待 Mac 方案评审——Swift 工件流程需 Mac 端协同）**｜
裁决依据：gateway-pool-ux-optimization.md 块 O6 规划（用户 2026-12-11 交接确认「紧随 O5 独立交付，不阻塞单包轻量化与无头兼容」）｜
范围：`atlasfabric open`/`tray`/`start --tray` CLI + macOS NSStatusBar Swift 助手 + Linux SNI 托盘（gdbus）+ 状态轮询三态菜单｜
非目标：Electron/PyQt 等重依赖（规划原文排除）、Windows、托盘内嵌控制台（仅打开 WebUI）、Swift 助手源码外谈判｜
回退动作：patch 位回退（CLI 子命令与托盘为纯增量；助手缺席=darwin 托盘优雅降级不炸）；upgrade.py 链不动。

## 一、迁前审视（migration-review.md §1）

### 基线与范围
- **源/目标仓 SHA**：AF `origin/main` `292054f`（0.1.22 已发布，O1–O5 已合）；IF 冻结零触达。
- **边界一句话**：用户在桌面状态栏看到网关实时三态（运行中/池降级/已停止），一键打开 WebUI/复制 API 基址/控制其自有网关启停，无头环境自动静默跳过。
- **输入**：/api/status、/admin/pools/status（回环读面）、数据根本地 key（同信任域）。
- **输出**：CLI 三入口、darwin 助手二进制（预编译入库）、linux SNI 托盘（gdbus 驱动）。
- **状态写入者**：托盘零网关状态写入（启停/重启=对自有子网关的进程操作或 admin API 只读面消费）；菜单项不写配置。
- **外部依赖**：darwin=Swift 编译产物（Mac 端一次性构建）；linux=gdbus（glib2 桌面标准件，实机 /usr/bin/gdbus 在位）；无 DISPLAY/WAYLAND_DISPLAY 或无 SNI 注册者 → 静默安全跳过。
- **必须保留的失败行为**：网关启动路径零托盘阻塞（--tray 失败不炸网关）；A08 红线（不控制非自有网关）；单包轻量化（零新 Python 依赖）。

### 逐项过清单（migration-baseline.md @292054f）

| 清单 ID | 现状证据 | 本次处置 | 影响与验收口径 |
|---|---|---|---|
| **A01 产品发布（baseline:21）** | build-product.mjs:275-282 原生扩展禁令（.so/.dylib/.pyd）+ certifi cacert.pem 例外先例；**Swift 助手=Mach-O 原生二进制，Mac 编译物 Linux 端不可复现 → 双端同 sha 构建语义冲突（本块中枢）** | **纳入（裁定）** | **R-O6-1：助手=入库预编译制品**——Swift 源入仓、Mac 端一次性编译、二进制+sha256 锁定提交；双端打包同字节（确定性=打包确定性）；build 审计改精确白名单（darwin 运行时树唯一 Mach-O `af-tray-helper`+锁定 sha，其余原生即败）。备选拒：swiftc 用户机编译（Xcode 依赖）、PyObjC（C 扩展违 A01）。验收：双端构建同 sha + 审计断言 |
| A09 各槽验收（baseline:29） | Playwright 不适用（无浏览器面） | **纳入** | 双平台单测（linux 全路径可测；darwin 助手接口 mock）+ e2e 无头环境 SKIP 如实 + 真桌面/真机菜单栏手工验收（Linux vince-pc 桌面 + Mac M1 窗口族） |
| A08 网关接管（baseline:28） | 互斥/转移表语义（O3） | **纳入（边界）** | R-O6-3：托盘控制权分型——`start --tray`=自有子网关全控；独立 `tray`=只读+WebUI（不控制非自有网关） |
| A07 存量数据（baseline:27） | 数据根本地 key（cloud_secrets 域） | **纳入（只读）** | tray 轮询凭据从数据根本地读（同信任域）；菜单永不展示密钥；不新增写面 |
| A05/A06/A10/A12 | UI/分发/测试隔离/能力包 | **不适用/消费面** | 无新契约面；无头 SKIP 沿 #65 配方 |

### A07 持久配置 PR 检查（slot-12 契约）
- 零新增持久域；托盘偏好（如有）不落盘（进程内）；唯一 IO=读既有状态 API 与本地 key。

### 新发现问题（实锚注明）
- **N-O6-1**：build 审计禁令按扩展名（.so/.dylib/.pyd）——无扩展名 Mach-O 不被字面捕获，但审计意图覆盖；须显式白名单规则防「无扩展名原生二进制静默入包」后门。
- **N-O6-2**：__main__ 无独立 cmd_start/stop 函数（start 内联 main）——tray 的网关启停经子进程 `atlasfabric start`/SIGTERM 或 admin API，S1 定接口。
- **N-O6-3**：gdbus/busctl 实机在位（/usr/bin）——Linux SNI 走 gdbus 子进程零新 Python 依赖可行。

### 停止条件核查
不触 IF 仓；不改宿主外部文件；无头环境不阻塞；Mac 编译物走独立 PR 双端验收。**无阻塞（Swift 工件流程待 Mac 协同，见 R-O6-5）。**

## 二、方案（migration-review.md §2）

**推荐做法（S1–S5）**；备选=Electron/PyQt（规划原文排除）/Swift 源用户机编译（拒：Xcode 依赖）——见 R-O6-1。

- **S1 CLI 面**：`atlasfabric open`（webbrowser.open 控制台 URL，读 --root/--port 同参）；`atlasfabric tray`（独立托盘，只读模式）；`atlasfabric start --tray`（网关主进程起后 spawn 托盘随生灭）。RED：参数解析/分派/无头跳过。
- **S2 Linux SNI 托盘**：Python stdlib + `gdbus` 子进程驱动 StatusNotifierItem（Id/Title/IconName/Menu 经 D-Bus menu model）；状态三态图标切换；无图形/无注册者 → 静默 exit 0；gdbus 缺失 → fail-visible 提示（不炸）。测试：FakeGdbus runner（命令序列断言）+ 无头跳过 + 三态映射。全路径 linux 可测。
- **S3 darwin 助手接口**：helper 协议=stdin 行式 JSON（状态推送）+ stdout 事件行（菜单点击）；Python 侧 spawn/读写/降级（helper 缺席→日志+no-op 不炸）；Swift 源入仓 `contrib/macos/af-tray-helper.swift`（编译归 Mac，R-O6-5）。测试：协议编解码 + 缺席降级 + spawn 生命周期（macOS 路径参数化在 linux 可测）。
- **S4 状态轮询面**：轮询 /api/status + /admin/pools/status → 三态映射（运行中=网关 in 状态 ok / 池降级=任一池 fallback 或降级 / 已停止）；本地 key 读取（auth≠off 时携带）；轮询间隔常量 5s + 退避。RED：三态映射/降级退避/凭据携带。
- **S5 验收**：双平台单测 + e2e（无头 SKIP 步 + gdbus 在场冒烟可选）+ 0.1.23 三镜像+双 CHANGELOG + **Swift 工件入库流程**（Mac 编译 PR：binary+sha256+审计白名单激活——助手到位前 darwin 托盘为降级态，不阻塞本块发布）+ 真桌面/真机手工验收清单。

**失败语义**：无头/无 SNI=静默跳过；gdbus 缺失=fail-visible 不炸；helper 缺席=降级 no-op；网关不可达=托盘「已停止」态照常轮询。

**复用面**：__main__ argparse 面、/api/status+admin/pools/status 既有读面、#65 无头 SKIP 配方、build 审计例外先例（cacert.pem）。

## 三、Rulings（草案期）

- **R-O6-1（A01 中枢裁定）**：Swift 助手=**入库预编译制品**——Swift 源入仓（可审计），二进制由 Mac 端（darwin owner）一次性编译后连同 sha256 提交入库；双端构建仅打包该字节（确定性=打包确定性，双端同 sha 保持）；build 审计新增精确白名单：darwin 运行时树唯一 Mach-O `af-tray-helper`、sha256 锁定匹配，其余任何原生二进制即败（N-O6-1 后门封死）。代价：二进制供应链信任=入库审查面（Mac 构建位+双端验收覆盖）；重审窗口=收官审计供应链项。
- **R-O6-2（Linux 零依赖）**：SNI 经 gdbus 子进程（glib2 桌面标准件），**零新 Python 依赖**；无 DISPLAY/WAYLAND_DISPLAY 或无 SNI 注册者 → 静默安全跳过（exit 0），绝不阻塞网关启动（规划原文钉死）。
- **R-O6-3（控制权分型）**：`start --tray`=自有子网关（启停/重启全控，随生灭）；独立 `tray`=只读+打开 WebUI+复制基址（A08 红线：不控制非自有网关）。
- **R-O6-4（凭据面）**：轮询凭据从数据根本地读（同信任域）；菜单永不展示密钥；受限段降级沿 O4/O5 钥匙面语义。
- **R-O6-5（Mac 协同位）**：Swift 编译=Mac 端支援位（darwin owner）——源码随本 PR 入仓，Mac 独立 PR 提交编译产物+checksum；到位前 darwin 托盘降级态可发布（不阻塞）。

## 任务分解（TDD）

- [x] S1 CLI 三入口（RED：解析/分派/无头跳过）——bf8af75（+11 用例，全套 1430 绿；RED=argparse 拒 open/start 未分派 + tray_linux 缺席 + __main__ 无 subprocess 注入面；open=webbrowser.open 控制台 URL http://127.0.0.1:\<port\>/（--root/--port 同参、缺省 运行态锁>DEFAULT_PORT）、失败 fail-visible exit 1；tray=分派+无头静默跳过（R-O6-2）；start --tray=端口绑定成功后 spawn 托盘子进程携 --parent-pid 随生灭、spawn 失败仅记 warn JSON 不炸网关）
- [x] S2 Linux SNI **接口骨架**（RED：FakeGdbus 命令序列/三态/无头跳过/fail-visible）——fcc64ec（REV-O6-5 口径修正：状态机/控制权分型/失败语义/菜单模型全链可测可复用；真桌面显示需 N-O6-4 helper——顺延至 ELF 编译 PR 后；cmd_* 序列=接口规格+FakeGdbus 回归面，资产不废+20 用例，全套 1450 绿；命令序列三段式见下「S3 对齐参考」；无头/无注册者=静默 0、gdbus 缺失=fail-visible exit 1（stderr，不炸）、同态图标去抖、状态器异常保守 stopped；菜单控制权分型 R-O6-3：owned 六项全控/独立 tray 只读三项（A08 红线：启停重启不进菜单而非置灰）；dispatch_action 注入 handler（未知动作/回调异常收敛）；实机 /usr/bin/gdbus NameHasOwner argv 形冒烟 rc=0 `(true,)`）
- [ ] S3 darwin 助手接口+Swift 源入仓（RED：协议编解码/缺席降级/生命周期）
- [x] S4 状态轮询三态映射（RED：三态/退避/凭据携带）——b694596（+29 用例，全套 1479 绿；RED 两级=ImportError tray_state 缺席 → 模块在位 3 失败钉 tray_linux 节拍接线；三态判定表驱动 21 行（瞬态回退 cooldown/local_not_ready 与无落点 no_ready_target/fallback_disabled/no_compatible_target 计降级；配置形状 pool_disabled/location_not_allowed/no_evidence/cloud_model_missing/profile_model_missing/cross_location_disabled 不计；池面不可得保守降级自愈）；PollScheduler 5s 基值+翻倍封顶 60s+成功回基值；R-O6-4 本地 key 双读面携带（policy≠off 经 config.key_value 读 secrets 域）+全链脱敏（异常文本不外泄）；自有子网关形态父进程探测保持 5s 节拍不被退避放大）
- [x] S5 验收+版本 0.1.23（双平台单测+e2e SKIP 步+三镜像+双 CHANGELOG+Mac 编译位清单+手工验收清单）——全套 1510 passed+1 skipped+85 subtests 绿；e2e 36 步 59 PASS（两缺口收口见处置记录：启动器 tray/open 直通+协议紧凑分隔符，均 TDD）；版本位三镜像+lock bump 0.1.23（镜像钉绿）；双 CHANGELOG 落稿；候选包 sha256=af181051…746b（60,227,816 bytes——Mac 终审勘误后真头候选；91f9595b=旧头 0973151 物作废）；启动器测试套件全绿（test_tray_and_open_subcommands_passthrough）；编译位清单+双端手工验收清单落 ledger（S5 验收材料节）；发布时序按 REV-O6-4 时序钉（取代 P-O6-2）：本 PR 合入 → 0.1.23 tag（不等工件）；双编译 PR 独立线随后

## 进入实现的最小记录（migration-review.md §2）

`设计状态：草案 v1（待 Mac 评审——R-O6-1 工件流程与 R-O6-5 协同位需 Mac 确认）｜裁决日期与范围：规划@2026-12-11 用户确认；本块=O6 全量｜保留项：A01 确定性（打包语义）、A08 非自有网关红线、无头兼容、单包零新 Python 依赖｜必验平台与隔离方式：linux 全路径单测+darwin 接口参数化单测+e2e SKIP 步+真桌面/真机手工验收（Mac M1 族）｜回退动作：patch 位回退（纯增量）｜负责端：vince-pc 实施；Mac 评审+Swift 编译支援位+真机菜单栏终验`

## 实施记录（2026-12-12 vince-pc，S1/S2/S4 三片；S3/S5 待 Mac 方案评审）

### S2 gdbus 命令序列形态（S3 darwin 助手接口对齐参考）

等价语义面：探测 → 注册 → 三态图标推送 + 菜单动作回调（handler 注入）。

1. 探测：`gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus --method org.freedesktop.DBus.NameHasOwner org.kde.StatusNotifierWatcher` → `(true,)`=注册者在场；false/失败=静默降级（同无头）
2. 注册：`gdbus call --session --dest org.kde.StatusNotifierWatcher --object-path /StatusNotifierWatcher --method org.kde.StatusNotifierWatcher.RegisterStatusNotifierItem org.atlasfabric.Tray`
3. 图标推送（三态变化时）：`gdbus call --session --dest org.atlasfabric.Tray --object-path /StatusNotifierItem --method org.freedesktop.DBus.Properties.Set org.kde.StatusNotifierItem IconName '<atlasfabric-tray-running|atlasfabric-tray-degraded|atlasfabric-tray-stopped>'`

菜单模型（dbusmenu item 面，R-O6-3 分型）：owned=`open_webui/copy_api_base/start_gateway/stop_gateway/restart_gateway/quit_tray`（六项，id 1-6）；独立 tray 只读=`open_webui/copy_api_base/quit_tray`（启动/停止/重启不进菜单——A08 红线）；文案纯静态无 URL/密钥；action 键 → 注入 handler（`tray_linux.dispatch_action`，闭包绑定 root/port）。

### 设计冲突（待评审分级，未自行修）

- **N-O6-4（S2 实施发现）**：`gdbus` CLI（call/emit/monitor/wait/introspect）**无 D-Bus 对象导出能力**——S2 交付的命令序列/菜单模型/降级语义为 FakeGdbus 断言的接口形态（全链可测：无头静默、gdbus 缺失 fail-visible、注册失败降级、三态推送、控制权分型），但真桌面显示 StatusNotifierItem 需长驻进程导出 `org.kde.StatusNotifierItem` + `com.canonical.dbusmenu` 对象，一跳式 gdbus 调用做不到（RequestName 随调用进程退出即释放）。候选出路（评审裁）：Linux 侧轻量 helper 制品沿 R-O6-1 Mach-O 白名单同构流程（glib2 C 源入仓+双端锁定 sha）；或 darwin 助手（S3）协议扩展为跨平台单 helper。到位前 Linux 托盘=降级骨架态（可发布，同 R-O6-5 darwin 缺席语义）。
- handler 分派面已就位，真实事件源（dbusmenu Event / 助手 stdout 事件行）= S3/评审范围；S2/S4 未实现动作体（open_webui/copy_api_base/启停重启的执行体待接）。

### 既存环境性 flake 观察（只列，未自行修——非本块引入）

全套回归期间 4/5 轮在 block5/6/9 生命周期族各现 1-3 例失败，均为 stub 引擎 `OSError: [Errno 98] Address already in use`；失败用例逐轮漂移、隔离复跑恒绿、S2 commit 树对照跑 1450 全绿、S4 树第 5 轮 1479 全绿。机制：`tests/_harness.py fresh_port()` 的 pid 派生段 `28900+(pid%2000)*3`（可达 ~36400）与内核临时端口段 `32768-60999` 重叠（实机 ip_local_port_range 实测），测试自身活跃回环连接可占住 stub 待绑端口。归评审裁量：fresh_port 段下移（如 20000-28000，避开临时段）或 bind 重试。与 O6 diff 零机制关联（块12 测试零真实 socket/子进程）。

### 安全观察（只列，等主会话分级）

1. 托盘子进程（start --tray spawn / 独立 tray）以网关同权限运行并经 R-O6-4 读 secrets 域明文 key（同信任域内存态携带，仅进 Authorization 头；无落盘、无日志、菜单永不展示——测试钉三处）。若评审认为托盘无需密钥面，可裁掉 read_bearer_key 收窄（读面 0.1.x 本不门控，携带仅为受限遥测面预备）。
2. `atlasfabric open`/`tray` 的 URL 由本地端口数值拼接，无用户可控字符串；webbrowser.open 直调不经 shell，无注入面。
3. tray_state 取面异常文本一律不外泄（_fetch_json 吞 OSError/ValueError、make_state_poller 外层兜 Exception——异常对象可能夹带请求面信息；测试钉）。
4. fail-visible 走 stderr（`start --tray` 子进程 stderr 继承、stdout=DEVNULL 隔离），托盘零 stdout 输出面。

### S4b 处置（安全评审第十批收口 + 自察根因修复，单 commit 968a6c3；全套 1490 绿）

- **S4b-1（#1 状态请求零凭据）**：poll_gateway/poll_pools/_fetch_json 撤 key 携带与 Authorization 头（两读面 0.1.x 回环免认证——R-O6-4 状态面「携带」语义经评审撤回）；read_bearer_key 保留函数体为 admin 面专用凭据接入位（复用前须先验证目的地：专用 status-only 凭据）。RED=FakeOpener 双面头断言（policy=all+本地 key 在场仍零头）+ 签名断言。
- **S4b-2（#2 专用 opener 禁代理拒重定向）**：prod_opener()=build_opener(ProxyHandler({}), _RefuseRedirectHandler)——环境代理（http_proxy/https_proxy/all_proxy）绝不被咨询（build_opener 惯用法：空 dict 跳过默认 env-ProxyHandler、自身无 \*_open 方法不入 handlers ⇒ opener 内零代理处理面）、3xx 一律 HTTPError 拒跟跳。生产面回归测试（非注入面）：真回环 stub + http_proxy 死端口（先实证清 no_proxy 后默认 urlopen 必走代理的 RED 前提）+ 302 不跟跳（跳转目标零请求）+ handler 形态断言。
- **S4b-3（#3 硬截止+字节预算）**：READ_BUDGET_BYTES=1MB 超限截断失败不解析（超大合法 JSON/永 EOF 病态响应均拒收）；deadline=monotonic 覆盖连接+头（socket timeout 逐操作）+体（分块读累计计时）——取舍如实：比「单次 read(预算)」多 ~10 行，换滴流响应体总时长上界（逐块超时叠加无法绕过总预算）。父进程活性监测耦合确认：父检查本在每拍顶部先于 poll，poll 经预算+deadline 后单次最坏有界，`--parent-pid` 死亡最迟一拍内检出（结构 pin + deadline pin 双测试钉）。
- **S4b-4（自察 fresh_port 根因修复）**：port_base_for(pid)=10000+(pid%16384) ∈ [10000,26383] 恒在内核临时段 32768-60999 下方（旧式 28900+(pid%2000)*3 可达 ~36400 与临时段重叠 → Errno 98 stub 绑定冲突 flake，根因注释落 harness；择派生段下移而非 bind 重试——代价最小且消冲突源）。RED=任意 pid 派生值恒 <32768 单元断言 + 段槽分散断言（16384 槽 > 旧 2000 槽）。修复后全套首轮即绿（临时段冲突源消除，旁证上节根因判定）。

## 评审收编 v2（2026-12-12 Mac 双回线：方案评审 05:53Z pr106-7645787445 + 增量评审 07:16Z pr106-7647080991）

### 回线 1（方案评审，@4f162d9）

- **R-O6-1 确认**：Swift 助手=入库预编译制品流程成立（swiftc 6.4.2 / SDK 27.2 实锚在位）。
- **R-O6-5 确认（Mac 承接）**：Mac 独立 PR=binary+sha256+build-info，目标 main，0.1.23 tag 前合入。

### 回线 2（增量评审，@47b29a1）

- **S1/S2/S4 实施核读通过**（S2 控制权分型评语：「启停重启不进菜单而非置灰」比预想置灰方案更干净；S4 三态判定/退避/脱敏分型清晰）。
- **N-O6-4 裁决=候选 a**（拒候选 b 跨平台单 helper——双 UI 后端耦合不划算；两小 helper + **共享 JSON 行协议**=Python 侧单实现）。五落地条件：
  1. 源码入仓：glib2 **libgio** C 源（GMainLoop + GDBusConnection 导出 `org.kde.StatusNotifierItem` + `com.canonical.dbusmenu`；glib2=既定桌面标准件，零新运行时依赖）；
  2. vince-pc 编译 → binary + sha256 + **build-info manifest**（gcc 版本+完整编译命令+源文件 sha256）→ 独立 PR；
  3. build 审计白名单扩**双树双锁**：darwin 唯一 Mach-O `af-tray-helper` + linux 唯一 ELF `af-tray-helper`，各锁 sha，其余原生二进制即败；
  4. 缺席语义：linux helper 缺席=降级骨架态可发布（同 R-O6-5 darwin 缺席），绝不阻塞；
  5. 双端验收：vince-pc 构建 ELF，Mac artifact-accept 验 sha256（与 tgz 三方对账同链）。
- **P-O6-3 随此裁决关闭**（gdbus CLI 驱动菜单树不可行被实施证实；helper 内 libgio 原生导出面天然解决）。
- **flake 分级**：同意定性（非 O6 引入）；**裁决=独立小 PR 修（段下移+可选 bind 重试双保险），不混入 O6 diff（块纯度）**；优先级中。处置：S4b-4 已先落 O6 分支 → **抽出**（O6 内 revert harness 改动 + 独立分支携修复走独立 PR；独立 PR 采评审建议段 [20000,28000] + 保留 pid 派生分散 20000+(pid%8000)∈[20000,27999]——段下移本质不变、分散 8000 槽；bind 重试为「可选」不采纳，冲突源已消除）。
- **安全分级**：#1 托盘内存态 key 携带**保留可接受**（同用户同信任域无特权增量；三处钉测试已在案；收官审计若求最小化，`read_bearer_key` 单点回收）；#2/#3/#4 **采纳现状** ✓。
- **S3/S5 放行**（按本裁决推进）。

### v2 钉死项（评审「待收编清单」逐条落定）

- **P-O6-1（build-info manifest）**：写入 R-O6-1/N-O6-4 落地条款——**双 helper 各一份**（darwin=swiftc 版本+完整编译命令+源文件 sha256；linux=gcc 版本+完整编译命令+源文件 sha256），随各自编译 PR 提交。
- **P-O6-2（助手入库时序）**：**采评审推荐序钉死**——本 PR（仅源码：swift + C）合入 → 双编译 PR（Mac darwin binary / vince-pc linux ELF，各携 binary+sha256+build-info manifest）先后合入 → 0.1.23 tag。**双 helper 到位发布**：两编译 PR 未合前不打 0.1.23 tag（absent-OK/present-must-match 两态语义仍随代码实现，但发布时序按推荐序收紧）。
- **N-O6-4 五条件**：上节全文收录，任务分解新增 **S3b（Linux libgio C helper 源入仓）**。

### 任务分解增补

- [x] S3 darwin 助手接口+Swift 源入仓（RED：JSON 行协议编解码/缺席降级/生命周期）——两片：①`tray_protocol.py` 协议面（RED=模块缺席 10 失败→GREEN：encode_state_line 三态闭合集 ValueError fail-fast+菜单透传+无行尾换行（分帧归写者）；decode_event_line v1/type/action 闭合集校验+畸形/越集/超预算行（64KiB）fail-soft 丢弃+多余字段容忍；+10 用例 19 subtests）；②`tray_helper.py` 后端+`__main__` 归一（RED=模块缺席→GREEN：resolve_helper_path（ATLASFABRIC_TRAY_HELPER 覆盖+`_native/af-tray-helper` 缺省，仅接受在场可执行——未安装=None 走降级）；run() 后端选择（helper 在场=协议循环：状态变化推行（同态去抖沿 S2）/事件排水 select 兼节拍等待/quit_tray 干净退出/stdin EOF=helper 随行退出（管道耦合生命周期）/helper 死亡或 spawn 失败=fail-visible exit 1；缺席：linux→tray_linux.run gdbus 骨架回退（S2 语义原样）、darwin/其他→降级 no-op JSON）；`__main__._cmd_tray` 撤平台分支改单入口 tray_helper.run（S1 分派测试同步更新钉 tray_helper.run）；+13 用例；FakeHelper（tests/_fake_tray_helper.py 五模式：emit/garbage/die-now/silent+sidecar 断言线格式）经 popen 注入面装配全链无真依赖；Swift 源入仓 `contrib/macos/af-tray-helper.swift`（AppKit NSStatusItem+readabilityHandler 行读+SF Symbols 三态+菜单哑渲染+quit_tray terminate；源=交付物，二进制走 Mac 编译 PR——R-O6-5）
- [x] S3b Linux libgio C helper 源入仓——`contrib/linux/af-tray-helper.c`（GMainLoop+GDBusConnection 自持 org.atlasfabric.Tray；/StatusNotifierItem（Id/Category/Status/Title/IconName/ItemIsMenu/Menu 属性+NewIcon/NewStatus/NewTitle 信号+Scroll/SecondaryActivate）+ /MenuBar（com.canonical.dbusmenu：GetLayout→(u,(ia{sv}av))、GetGroupProperties、GetProperty、Event(clicked)→stdout 事件行、AboutToShow；LayoutUpdated 信号随菜单重建）；**接口 XML 签名级实证**：自本机 libappindicator3.so.1/libdbusmenu-glib.so.4 内嵌 introspection 提取（非记忆稿——layout 节点=(ia{sv}av) 变体箱递归、Event(id,i;eventId,s;data,v;timestamp,u) 逐字段核对）；最小 JSON 解析器（递归深度 16 上界+行净校验+畸形整行丢弃）；三态图标 v1 用主题标准件（emblem-default/dialog-warning/dialog-error——免图标包可见；产品主题图标包=打包位后续项）；**本地编译验证延后**：libglib2.0-dev 需 sudo 交互安装（非阻塞——P-O6-2 时序里编译本就在合入后独立 PR，届时一并装）
- [x] S4c fresh_port 修复抽出（O6 revert + 独立 PR）——O6 内 revert 完成（harness 还原 47b29a1 + PortSegmentTest 移出，S4b 文件 9 passed 绿）；**独立 PR 延后至本 PR 合入后立开**（gate 判定实证：`packages/**` 含 `packages/product/gateway/tests/` 一律计 impl 线，现在开线即与 #106 冲突、若 PR 号更小还会反卡 O6——机制观察记收官审计候选）；修复分支 fix/fresh-port-ephemeral-overlap 本地 TDD 备妥（见下）
- [ ] S5 验收+版本 0.1.23（按 P-O6-2 推荐序：双编译 PR 合入后才 tag）

### S5 e2e 步 36 设计草案（托盘协议链，零桌面依赖可跑）

- a) 无头（无 DISPLAY/WAYLAND_DISPLAY）：`atlasfabric tray` → rc 0、零输出（R-O6-2 钉）。
- b) DISPLAY=:1（伪值，无 X/无 session bus）+ helper 缺席：tray_helper.run → 回退 tray_linux.run → gdbus NameHasOwner 失败 → 静默 0（降级骨架链真实二进制全走）。
- c) ATLASFABRIC_TRAY_HELPER=/nonexistent + 伪 DISPLAY：解析 None → 同 b 降级 → 0。
- d) helper 在场即坏（e2e 写 shebang 脚本 exit 1）：spawn 成功 → 立刻 EOF → fail-visible rc 1（「在场即坏=响亮失败」钉）。
- e) helper 在场可用（e2e 写 bash 假 helper：读首行状态 JSON 断言 `"type":"state"` 形 → 回 quit_tray 事件行）：对**真实运行态网关**全链 rc 0——JSON 行协议端到端，无桌面依赖（真桌面渲染归手工验收清单）。

## S5 验收材料（2026-12-12 vince-pc）

### Mac 编译位清单（R-O6-5 承接——独立 PR 内容契约）

- **制品**：`swiftc -O contrib/macos/af-tray-helper.swift -o af-tray-helper` 产物（darwin-arm64 Mach-O），落 `packages/product/gateway/atlasfabric_gateway/_native/af-tray-helper`（运行时树唯一 Mach-O）。
- **PR 三件套**：binary + sha256（`shasum -a 256` 输出全文落 `packages/product/gateway/atlasfabric_gateway/_native/af-tray-helper.sha256`）+ **build-info manifest**（`_native/af-tray-helper.build-info.json`：swiftc 版本 + 完整编译命令 + 源文件 sha256——P-O6-1 条款）。
- **审计白名单激活**：build-product.mjs 审计扩展（darwin 运行时树唯一 Mach-O `af-tray-helper` + sha 锁定匹配；linux 侧同构归 vince-pc 编译 PR）——双树双锁，其余任何原生二进制即败（N-O6-4 条件 3）。
- **验收链**：vince-pc 构建 ELF/Mach-O 双包后 Mac artifact-accept 验 sha256（与 tgz 三方对账同链——N-O6-4 条件 5）。

### vince-pc 编译位清单（N-O6-4 条件 2——独立 PR 内容契约）

- **制品**：`gcc -O2 -Wall -Wextra -o af-tray-helper contrib/linux/af-tray-helper.c $(pkg-config --cflags --libs gio-2.0)` 产物（linux-x64 ELF），同路径落 `_native/af-tray-helper`。
- **PR 三件套**：binary + sha256 + build-info manifest（gcc 版本+完整编译命令+源文件 sha256）。
- **前置**：`libglib2.0-dev`（本机缺 dev 头文件——需用户一次交互 sudo 安装；编译验证与 binary 生成在此之后）。
- **本地构建验证**（编译 PR 前）：编译零警告 + 真桌面（本机 GNOME/Wayland）手工冒烟。

### 手工验收清单（不入 CI——真桌面/真机）

**本机（vince-pc，Ubuntu GNOME/Wayland——SNI watcher 需 Ubuntu AppIndicator 扩展在场）**：

> REV-O6-5 口径：第 1-4 项（真桌面显示面）**显式顺延**至 Linux ELF helper 编译 PR 合入后执行（S2=接口骨架，gdbus CLI 无对象导出能力——N-O6-4）；当前可验=骨架面（降级链/失败语义），e2e 步 36 已覆盖其无桌面部分。
1. `atlasfabric start --tray`（自有网关）→ 菜单栏托盘图标出现；三态图标随网关状态切换（running=emblem-default / degraded=dialog-warning / stopped=dialog-error）。
2. 菜单六项全控：打开 WebUI（浏览器开控制台）/ 复制 API 基址（剪贴板实核）/ 启动 / 停止 / 重启（动作真实生效）/ 退出托盘（托盘消失、网关继续运行）。
3. `atlasfabric tray`（独立，网关已在跑）：只读三项（无启动/停止/重启项）；打开 WebUI/复制/退出可用。
4. 网关停止态托盘常驻：「已停止」图标照常轮询；重启网关后图标回 running。
5. 托盘进程 kill 后网关不受影响（companion 解耦）；网关 kill 后托盘 ≤ 一拍内随行退出（--parent-pid 形态）。
6. 菜单文案核查：无 URL、无密钥（R-O6-4 脱敏钉）。

**Mac（darwin-arm64，M1 族，编译 PR 合入后）**：
1. 同 1-5（图标=SF Symbols：network/exclamationmark.triangle/power；菜单栏 NSStatusItem 形态）。
2. App accessory 模式核查（Dock 无图标残留）。
3. stdin EOF 随行退出核查（Python 侧 Ctrl-C / kill 后 Swift 助手退场）。

### e2e 步 36（已入 product-e2e.sh——CI 必跑部分）

a) 无头静默（R-O6-2）；b/c) helper 缺席降级链（gdbus 缺席=fail-visible 契约分支 / watcher 在场=SKIP 归手工）；d) 在场即坏 fail-visible rc 1（stderr JSON tray_unavailable）；e) 假 helper 协议链端到端（读状态行断言 v1/type/三态/只读菜单三项=A08 分型钉 → 回 quit_tray → 真实网关全链 rc 0）；f) open 经 BROWSER=/bin/true 零副作用。

### S5 处置记录（e2e 两轮迭代收口）

- **集成缺口①（e2e 步 36a 抓获，单测盲区实证）**：产品 JS 启动器 `bin/atlasfabric.cjs` 子命令白名单无 `tray`/`open`——S1 CLI 只落 Python 面（`__main__`），打包启动器拒识 rc 2。TDD 修复：spawn.test.cjs 增 `test_tray_and_open_subcommands_passthrough`（RED=rc 2 → GREEN）——启动器加两子命令 python 直通（stdio 继承/退出码透传，与 init/config 同形）+ 用法行更新。教训落点：CLI 面变更必须过打包启动器直通测试（单测 in-process `__main__` 不覆盖 JS 分派层）。
- **集成缺口②（e2e 步 36e 抓获）**：`encode_state_line` 用 json.dumps 缺省分隔符（`": "`），e2e 侧录 grep 紧凑形不中。TDD 修复：协议面钉**紧凑分隔符**（`separators=(",",":")`——线格式规范形，行协议省字节；单测 RED=compact 断言失败 → GREEN=23+19 subtests 绿）。
- **e2e 终态**：36 步全绿 **59 PASS**（0.1.23 候选包当轮 sha=91f9595b…47a——旧头物，勘误后真头候选=af181051…746b；构建审计含新 contrib 源零违例）；36b/c 依环境走 SKIP 分支（本机真桌面无 watcher→实跑；watcher 在场桌面→SKIP 归手工验收清单）。
- **构建网络韧性**：python-build-standalone 运行时下载 6 轮 TLS 慢窗失败 → 幂等重试流水（残片清理+缓存跳过）第 7 轮成功。

## 评审收编 v3（2026-12-12 Mac fresh-context 方案评审定稿 v2，pr106-7649712660 @47b29a1 锚）

> 时序消歧：本评审派发 05:06Z（锚 @47b29a1=5 commit，早于 S4c/S3/S3b/S5 推送）；其 07:16Z 增量评审（7647080991）在派发之后落——两评对 N-O6-4 的时序分歧以**增量评审为 operative**（候选 a 已裁并落地），本文 REV-O6-5 推荐候选同为 (a)，仅「本块 vs 下块」分歧，ledger 留痕。REV-O6-4 时序钉取代 v2 收编的 P-O6-2 推荐序（后评审详尽版为准）。

### 逐项处置

- **REV-O6-1（darwin 2 红——结构性化解实证）**：被 S3 重接线消解——`__main__` 平台分支已删（grep 0 处）、旧测试名 `test_dispatch_to_linux_tray` 0 处（改写为钉 `tray_helper.run`，该 mock 层无平台读）；`test_non_linux_degrades_noop` 显式 darwin 模拟在文件内恒绿。进程级 darwin 模拟实证不可行（urllib 在 Linux 炸 `_scproxy` 导入——采集期即炸，非测试面），以结构证据+文件内 darwin 用例收口。
- **REV-O6-2（401/403 哨兵——本批实作，TDD）**：`tray_state` 增 `AUTH_REJECTED = "auth-rejected"` 常量哨兵——`_fetch_json` HTTPError 单独分型（401/403→哨兵，其余码照旧 None）、两 poller 透传、`map_state` 哨兵→degraded（网关 HTTP 层应答 401=非「已停止」；无法确认全绿即亮警示原则）。RED=AuthRejectedSentinelTest 5 失败 → GREEN=33 passed+27 subtests。常量串非异常对象（异常文本永不出境）。
- **REV-O6-3（R-O6-1 确认+六钉）**：R-O6-1 **确认成立**。六钉落点：①arm64-only（产品 RUNTIMES 实况一致）✓记账；②binary 不入 gateway 源树+独立 staging 仅入 darwin 树+git 100755→**工件 PR 执行**；③**magic-byte 审计空白名单当块封门——本批实作**（build-product.mjs：Mach-O 双字节序+fat/ELF/PE 文件头扫描，非白名单原生即败；白名单=scripts/native-allowlist.json 唯一事实源，缺席=空白名单；staged helper mode=755 断言随白名单条目生效。实证：植入 fake Mach-O → RED「staging 含非白名单原生二进制」→ 移除 → GREEN）；④ABI 钉（-target arm64-apple-macos12 零捆绑 dylib）→工件 PR；⑤溯源锚（.sha256 头注释记源 SHA+swiftc 版本；编译自合入后 main 顶）→工件 PR；⑥.gitattributes binary 钉→工件 PR。
- **REV-O6-4（R-O6-5 确认+时序钉）**：R-O6-5 **确认，Mac 接单**。时序钉四条收编：工件 PR=独立实现线（#106 合入后开线，Mac owner）；**0.1.23 不等工件**（helper 缺席降级面=本版 darwin 交付面）——**取代 v2 的 P-O6-2 推荐序**，双 CHANGELOG 已同步改；源变更⇒sha 重锁同 PR；Mac 自编译不自证（S3 Swift 源 fresh 评审已过+工件 PR 由 vince-pc owner 评审+双端同 sha 验收）。
- **REV-O6-5（N-O6-4 分级）**：候选 (a) 与增量评审裁决一致（Linux ELF C 助手沿 R-O6-1 同构、vince-pc 原生编译对称、零新 Python 依赖守住）；时序分歧以增量评审为 operative（S3b 已落地）。**口径修正收编**：S2 交付=「Linux SNI **接口骨架**」（状态机/控制权分型/失败语义/菜单模型真实可测可复用，真桌面显示需 helper）——任务分解 S2 行与手工验收清单已同步改注；Linux 真桌面显示验收**显式顺延**至 ELF helper 编译 PR 后；S2 cmd_* 序列降级为接口规格+FakeGdbus 回归面（资产不废）。
- **REV-O6-6（fresh_port flake）**：与增量评审 §三 同源——已按其裁决执行（O6 内 revert + 修复分支 faf3dcc 备妥待 #106 合入后立 PR）。
- **REV-O6-7（安全四条）**：#1 密钥面保留 R-O6-4（与增量评审一致；REV-O6-2 哨兵本批配套后语义完整）；#2/#3/#4 通过 ✓。S3 注意点（darwin helper stdout=事件流隔离）已由设计满足：helper stdout=PIPE 由 Python 侧消费，托盘进程自身 stdout 隔离语义不变。
- **Rulings 汇总表判定**：迁前审视 ✓/R-O6-2 ✓/R-O6-3 ✓（--parent-pid 标注内部旗标小注收编——S1 help 文本已含「start --tray 传入的父网关 pid」表述 ✓）/R-O6-4 ✓（配套后）——全部与实现对口。

### 口径与清单修正（REV-O6-5 落实）

- 任务分解 S2 行注记：**Linux SNI 接口骨架**（原「Linux SNI 托盘」超称——真桌面显示需 N-O6-4 helper，顺延）。
- 手工验收清单（本机）1-4 项（真桌面显示面）标注**顺延**：ELF helper 编译 PR 合入后执行；当前可验=骨架面（降级链/失败语义/gdbus 探测链）——e2e 步 36 已覆盖其无桌面部分。

## 终审收编（2026-12-12 Mac 终审新头 pr106-7650258183 @489e59e + 双端验收）

- **终审通过（含 v3）**：v3 增量复核过（哨兵/magic-byte 封门/时序钉全 ✓）；代码面结论延续 0973151 终审（协议逐行过、双 helper 源审计零危险模式、包内零 _native 零 contrib=源码-only 发布形正确）。
- **双端验收过——候选勘误收编**：真头 489e59e 候选=**af181051…746b**（60,227,816 B）；28488a5c…a7e=CHANGELOG 终稿前中间树产物**作废勿引用**（Mac 回滚重建逐字节复得根因确证）；91f9595b=旧头 0973151 物作废。vince-pc 重建 489e59e 逐字节复得 af181051…746b（双端同 sha 三数据点同判：Mac 构建两次恒等+回滚重建+vince-pc 独立重建）。
- **Mac 全套件本机复跑**：1507 passed+4 skipped+91 subtests（5 failed=darwin 预存五例与 O6 无关）——与 vince-pc 1515+1 skipped+91 subtests 及 CI 四绿合流。
- **发布链授权**：用户「终审过了就继续发版」→ 合入 → 0.1.23 tag（以 main 构建为准）→ Release → publish.yml → 三验；双编译 PR=合入后独立线（REV-O6-4 时序钉）。

## 发版收口（2026-12-12 vince-pc 发版主责；发布链全记录）

### 发布链时序

1. **合入**：PR #106 merge → main `71cc230`（CI 四绿 @14efd06：af-mainline/impl-line-gate/product-e2e 1m23s/test-build 10m42s；合并树与分支头 diff 空——同一性核对）；main 合并提交独立构建 = `af181051…746b`（第四数据点）。
2. **tag**：`v0.1.23` annotated @71cc230（制品 sha256 记入 tag message）。
3. **Release**：双资产（tgz 60,227,816 B + .sha256）；GitHub 计算 digest=`af181051…746b` 与本地逐字节同。
4. **publish**：
   - run1 `48967491189`：publish 步 **exit 0 但服务端写未落**（packument time 表止于 0.1.22）+ 复核步 8 轮 585s 全 404 判红（failure）；
   - run2 `48968689751`：publish 步 **E403 "previously published versions: 0.1.23"** —— **写路径权威确证 run1 写已落**（time 表当时读路径仍滞后）；
   - 读路径随后收敛：latest=0.1.23 在册。
5. **三验（发版端独自完成）**：① integrity sha512 逐字符 MATCH；② SLSA v1 provenance + npm publish attestation v0.1 在案；③ dist-tags.latest=0.1.23；④ registry 原件下载 sha256=`af181051…746b`（60,227,816 B）与本地/Release/双端验收候选逐字节同。

### 运维注记（publish 复核步专项第五例 + 写路径静默失败新形态）

- **第五例传播超窗**，且滞后史无前例：跨 run1 全复核窗（585s）+ run2 至 403 时点（>10 分钟）——读路径（packument CDN）落后写路径整个窗口。
- **新形态**：`npm publish` exit 0 但写延迟落账（run1）——「publish 步 success」不再单独可信。
- **判据修正**（收编）：复合判据=packument **time 表**（写路径权威在册证据）+ 直连 versions 表 + 403 "previously published" 语义（=写已落、重发必撞）；「勿重发」的 409 风险仅在 time 表**有**收录时成立。归 publish.yml 复核步加长专项（收官审计候选已在案——本例加重优先级：退避窗与「time 表在册即止」双修）。

### 收口状态

- npm `@atlaswork/atlasfabric` latest=**0.1.23**（registry 原件四验对账毕）；本块（块12 O6）**全链闭环**。
- 遗留线：PR #107（fresh_port 修复，独立线在办）；Mac swiftc 工件 PR（REV-O6-3 钉 2/4/5/6 契约=ledger「Mac 编译位清单」节，0.1.23 不等工件）；L1/M1 真机窗口（runbook 备好）；Linux 真桌面显示验收（顺延至 ELF helper 编译 PR 后）。
- 收官审计挂账不变（O4/O5 已知限制四项、requested_model 语义、params docker env 通道、Swift 二进制供应链项、publish.yml 复核步加长【本例加重】、tests 路径 impl 线判定观察）。

## 安全评审波处置（第十一批：0.1.23 收口推送自动评审三 finding，2026-12-12）

- **#1（HIGH，build-product.mjs magic-byte 审计——延窗记账+工件 PR 契约补强）**：finding 建议「按平台断言制品格式+拒绝脚本形态+按实际长度比对签名」。现状=空白名单最严态（任何原生 magic 即败），白名单条目侧已 enforce sha256 锁+exec 位断言；magic 集按偏移 0 判定——可加载原生格式（Mach-O/fat/ELF/PE）头签名必在 0 偏移，绕过=产出不可加载文件。**收编**：白名单条目 schema 升级（每条目附 platform+期望格式断言 darwin=Mach-O/linux=ELF）随 Mac swiftc 工件 PR 落地（REV-O6-3 钉 2/4/5/6 同批）——归 Swift 二进制供应链收官审计项（已在挂账）。
- **#2（MEDIUM，tray_helper 注入面——记账，单点回收位）**：ATLASFABRIC_TRAY_HELPER env 覆盖=设计内开发/诊断注入点（Mac 评审核过的 resolve_helper_path 契约+测试钉）；威胁模型=能设 env 者同用户同信任域（可 PYTHONPATH/自跑代码，无特权增量）；validation 与 spawn 用同一 Path 对象无错位。**收编**：收官审计若求最小化——override 收窄为显式 dev 形态或绝对路径化单点回收（同 REV-O6-7 #1 read_bearer_key 回收思路）。
- **#3（MEDIUM，tray_state deadline——现状符合设计，前提不成立）**：finding 前提「单次缓冲读绕过总预算」与实现不符：read(min(chunk,remaining)) 受 socket timeout（open_fn timeout 逐操作）钳制，每块读取后 deadline 复核——总时长上界 ≈2×timeout（末块可溢出一次 sock 超时），有界且测试钉（S4b-3 结构 pin+deadline pin）。urllib 无可取消传输；改 httpclient+线程化取消与上界收益不成比例。**收编**：ledger S4b-3 行注记如实修正（上界≈2×timeout 而非「恰 timeout」）；不动代码。
- 同面再报只记账（文件终态令：build-product.mjs 审计段/tray_helper resolve 段/tray_state fetch 段）。

## 安全评审波处置（第十二批：0.1.23 收口后自动评审，2026-12-12）

- **#2（HIGH，bin/atlasfabric.cjs 模块搜索路径——v1 待办）**：`python -m` 执行默认前置 CWD 至 sys.path[0]——用户在含阴影 `atlasfabric_gateway/` 包的目录调 CLI ⇒ 阴影包胜出（任意代码执行）。**修法（v1，小 PR）**：启动器 spawn env 增 `PYTHONSAFEPATH: '1'`（Python ≥3.11 去 CWD 前置；vendored 3.11.18 支持；PYTHONPATH=gwDir 注入不受影响）+ shadow-CWD 阴影胜出/被除双测试。**排程**：实现线随 PR #107 合入后立开（单实现线门禁）。威胁面注记：需攻击者可控 CWD+用户恰在其下调 CLI=同用户本地向量（中等），硬化成本一行故走 v1。
- **#1（HIGH，build-product.mjs 审计——同面记账）**：与第十一批 #1 同面（文件终态令在效）；新增角度「保留路径按平台独立于 magic 审计+最终档案内容复核」=已收编的白名单条目 schema 升级随工件 PR 落地项（现态空白名单=保留路径语义尚未生效——helper 制品入树前无路径可保）。
- **#3（MEDIUM，tray_state deadline——同面记账）**：与第十一批 #3 同面（文件终态令在效）；「真回环慢头回归测试」记 0.1.24 可选增强（现有上界分析≈2×timeout 有界+结构/deadline 双钉维持）。
- 摘要级 +2 同波归并；同面再报只记账（终态令维持）。

## M1 真机缺陷波处置（0.1.25：darwin 无头门 + Bug A/C，2026-12-13）

- **darwin 无头门平台感知（PR #115 已合入）**：M1 真机实证 `is_headless` Linux 口径误杀 darwin（Aqua 恒不设 DISPLAY）——darwin 豁免 + `platform` 注入参；Mac fabric-reviewer 评审通过（无阻断），合入后 M1 免绕门复验 PASS（unset DISPLAY 直跑 helper 挂载存活）。
- **Bug C 动作体接线（本波收编）**：上文「S2/S4 未实现动作体待接」挂账兑现——只读对 `open_webui`/`copy_api_base`（URL 口径与 `open` 命令同源；剪贴板件 darwin=pbcopy/wayland=wl-copy/X11=xclip；API 基址=`http://127.0.0.1:<port>/v1` 与启动器 `api_url` 同口径）+ owned `stop_gateway`（SIGTERM 父网关，随网关生灭自退）接线入 `_make_tray_handlers`；`dispatch_action` 未接线/异常改 stderr fail-visible（M1 教训：静默 no-op 不可诊断）。
- **Ruling：`start_gateway`/`restart_gateway` 另账设计（不在本波）**——与「随网关生灭」存在张力：owned 形态父死托盘即退 ⇒ `start_gateway` 无可达状态；`restart_gateway` 需停-起-重锚舞步（重启后 parent_pid 重绑，托盘生命周期锚定重构）。菜单项暂保留（SDD:85 面），点击经 dispatch stderr 提示（fail-visible）；设计裁决（菜单撤项 vs 托盘脱离父锚定 vs 网关 API 驱动重启）留 M1 目视后与用户/Mac 定。
- **Bug A 启动器旗标透传（本波收编）**：上文安全波十二批 #2 同文件新发现——`parseArgs` 丢 `--tray`、`buildStartArgs` 无 tray 位 ⇒ 产品入口 owned 形态不可达；全链透传 + e2e 36g（buildStartArgs 单元断言，realpath 解包路径）/36h（真启 ps 实证 argv 携旗标）双钉。

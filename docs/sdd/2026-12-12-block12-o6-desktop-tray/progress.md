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

- [ ] S1 CLI 三入口（RED：解析/分派/无头跳过）
- [ ] S2 Linux SNI 托盘（RED：FakeGdbus 命令序列/三态/无头跳过/fail-visible）
- [ ] S3 darwin 助手接口+Swift 源入仓（RED：协议编解码/缺席降级/生命周期）
- [ ] S4 状态轮询三态映射（RED：三态/退避/凭据携带）
- [ ] S5 验收+版本 0.1.23（双平台单测+e2e SKIP 步+三镜像+双 CHANGELOG+Mac 编译位清单+手工验收清单）

## 进入实现的最小记录（migration-review.md §2）

`设计状态：草案 v1（待 Mac 评审——R-O6-1 工件流程与 R-O6-5 协同位需 Mac 确认）｜裁决日期与范围：规划@2026-12-11 用户确认；本块=O6 全量｜保留项：A01 确定性（打包语义）、A08 非自有网关红线、无头兼容、单包零新 Python 依赖｜必验平台与隔离方式：linux 全路径单测+darwin 接口参数化单测+e2e SKIP 步+真桌面/真机手工验收（Mac M1 族）｜回退动作：patch 位回退（纯增量）｜负责端：vince-pc 实施；Mac 评审+Swift 编译支援位+真机菜单栏终验`

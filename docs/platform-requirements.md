# vince-pc（Ubuntu x86+NVIDIA）环境与验收台账

> 定位：**vince-pc 本机环境事实 + 双端验收职责**的登记处（2026-12-03 用户指示：落本仓）。
> **不是第二份迁移清单**——迁移/架构项一律以
> [docs/architecture/migration-baseline.md](./architecture/migration-baseline.md) 的 A-ID 为单一清单
> （Mac 端审视规则：不另立平行清单），新发现给新 A-ID 回填同一清单。
> 本机新环境事实随测随记、变更经 PR；不在 InferFabric 仓开需求 issue（IF 已冻结）。

## 协同基准（从 Mac 端同步，2026-12-03，PR #15）

- **IF 冻结**（2026-12-03 用户裁决）：InferFabric 仓不再迭代，例外仅契约对账与迁移配套 PR；
  吸收源 = 冻结时 main（`8c9f490` 起），生产锚定 v7.12.47；
- **终态**：AtlasFabric = 一个 npm 产品——控制台与有状态网关一起安装、启动，用户不接触 InferFabric；
  分期吸收旧实现，不做两套长期并行产品；
- **发布 / 归档分两次验收**：发布 = 干净机装 tarball 起网关跑通请求（双系统 + 获准硬件证明）；
  归档 = 旧能力逐项替代或有退役裁决 + 升级/回退演练 + 下游脱钩；生产切换与归档由用户另行授权；
- **先审视，再设计**：每次迁移按 [migration-review.md](./architecture/migration-review.md) 对照
  A01–A09 活清单逐项落盘裁决，才实施；
- **评审与门禁**：方案由 Mac 端 `fabric-reviewer` 独立评审，重大 PR fresh-context subagent 交叉；
  **合并门禁 = 双端本地验收**——vince-pc 负责 Vitest 双端证据 + Linux 侧验收（Playwright 4 视口 × 双主题在 Mac 端跑）。

## vince-pc 环境实测（2026-12-03）

| 项 | 结果 | 状态 |
|---|---|---|
| 端口 9200 / 9173 / 9174 / 9180–9189 | 全部空闲（`ss -tln`） | ✅ 可用 |
| 需避开 7890 / 8007 / 24678 | 均未监听 | ✅ |
| Node | v24.22.1（`/usr/bin/node`），满足根 `engines >=22`；nvm 未装——`.nvmrc`(22) 仅作版本基准，本地以系统 Node 24 跑 dev / Vitest | ✅ |
| 双端验收职责 | vince-pc：Vitest 全量 + Linux 侧验收留证（证据入 PR）；真 GPU / 生产重启类实测按基准另行获准 | 持续 |

## 双端验证分工（2026-12-03，与 Mac 端对齐）

合并门禁 = 双端本地验收。下表为 **vince-pc 承担的验证面**（Mac 端保留：Playwright 4 视口 × 双主题
门禁、`fabric-reviewer` 方案评审、dashboard_*.cjs 语义对齐）：

| # | vince-pc 必验项 | 依据 | 窗口 |
|---|---|---|---|
| V1 | OPEN PR 栈（#3 起）逐节点 Vitest 全量（Node 24 / Linux x86），输出留 PR——双端证据的 Linux 半边 | §6 矩阵、R5 | 当前栈 |
| V2 | **无相邻 IF 环境验收**：vince-pc 无 InferFabric clone——关键检查不得静默跳过（tokens.parity、类型再生成、产物构建不依赖旧仓路径） | A09 | 当前栈 + 壳/发布阶段 |
| V3 | Linux / Node 24 差异面：路径与大小写、系统工具依赖、engines 拦截行为、`~/.ssh/npmrc-atlas` 就绪性（只验存在，不触内容） | A06、发布流红线 | 逐 PR 触及即验 |
| V4 | Linux 侧构建产物验收：`npm run build` 岛构建清单完整性、size-limit 门禁 | §5.2、A01 | 逐 PR |
| V5 | 阶段 3 后端吸收的 Linux 运行依赖矩阵 + 阶段 4 发布验收 Linux 用例（干净机 tarball 起网关） | A06/A07、决策顺序 3–4 | 后续窗口 |
| V6 | RTX 5090D 真机签收（无 GPU 冒烟之外的真机证明） | A09、决策顺序 4 | **须用户另行获准** |

回填纪律（migration-review §3）：验收结果回填对应 PR 与 A-ID 原行（实现 PR/SHA｜平台与证据｜结果｜遗留）；
方案、合并、生产生效三件事分开记录。

## 栈验收记录（2026-12-03，V1 首轮）

OPEN 代码栈 #3→#19 共 **14 节点**逐节点验收完成（Vitest 全量 + build + 岛清单，每节点 SHA 指纹核验防串场，失败自动重跑一次区分 flake）：

- **13 绿**；岛产物单调 0→11，与 `build-islands` ISLANDS 数组一致；lockfile 仅 #5/#18/#19 变化；
- **#13 确定性红 ×2**：`StatusPanel.test.tsx`「今日请求 UTC」用例——Mac 已定性：**用例时间炸弹，#14（fb13e8a）有意修复，非时区问题**（原用例硬编码桶键 `2026-12-03`，组件按运行时 UTC 今日取桶 `StatusPanel.tsx:75`；恰在当日跑还撞趋势尾点 caption 同值双元素）——已闭环，不重开；
- **#14 flake**（requests 岛）+ 链头 settings 岛同型——Mac 已定性：**测试隔离债**（岛入口用例 `createRoot` 自挂载从不 `unmount()` → 孤儿根携带 5s Live interval / tab_active 订阅 / 在途 fetch 泄入后续用例；`test-setup.ts` 无全局清理；注册断言裸 expect 未包 waitFor）。产品代码仅 A04 一处真实缺陷且段3 已修，prod 无害。处置：**单开 A-ID = A10**（Mac 已回填 `ab00018`，PR #15 辖区分支）：teardown 补 unmount / test-setup 全局清理 / 断言包 waitFor / 修 requests.tsx 过时注释。精确形态（Mac 行文核实）：9/10 岛测试文件以 innerHTML 清场但不 unmount（仅段3 `routing.test.tsx` 显式 unmount）+ `test-setup.ts` 无全局兜底；验收门 = ①–④ 合入后全链（单测+e2e）连续三轮绿；
- V2：tokens.parity 预期 skipped（不计绿）；gen:api environment-limited（本机无 IF clone）；dist 无旧仓路径类引用（3 处命中均 UI 文案）——检查口径与 Mac 对齐为正则 `InferFabric[/\\]`；
- V3：`--engine-strict` dry-run=0；`~/.ssh/npmrc-atlas` 就绪；lockfile 归一化**复验修正**：npm 11 `npm ci` 在 main（4e5ad33）与链头（7169489）全新检出上均**零 diff**（幂等）——首轮记录的「1 行归一化」为一次性事件（内容未捕获、不复现），housekeeping PR 无对象、取消。后续凡见 ci 后 lockfile 出 M，先取 `git diff package-lock.json` 内容再处置；
- size-limit 链头未接线记 N/A；V5/V6 按分工后置；
- 逐 PR 证据共 14 条评论（#3–#14、#18、#19），链头汇总在 #19；Mac 复核 `7169489` 仍为链头，无增量补验。

## 状态更新（2026-12-04 午后）

- **代码栈 #3→#19 已全数合入 main**（04:56，链分支远端已删）；V1 逐节点证据评论转为已合链验收留痕；A10 ①–④ 仍未落地（main `test-setup.ts` 仍 1 行），验收门不变；
- **产品纵切落地并首发**：#20（0.1.1-rc.1 网关+控制台+双平台运行时）→ #22 **0.1.1 正式首发**（registry latest=0.1.1，06:24Z）→ #23 伺服/版本戳修复（rc.2）→ #24–#27 交付裁定 v1.1.3–v1.1.5（阶段④边界与版本节奏、security.db 随观测数据域迁移、控制台形态=新栈重构+逐页吸收岛链逻辑、③-1 范围=0.1.2 新壳六区 IA+首批 4 页、NVIDIA 签收窗口、协议转换桥新需求）；
- **vince-pc 角色更新**（交付方案 §3/v1.1.1–v1.1.2）：Ubuntu 侧**构建执行体**；阶段② 产品 e2e harness 14 步全 PASS 已留痕本机（`~/tmp/af-product-e2e-linux.log`，rc.1 tgz）——V5 的发布 Linux 用例由产品 e2e 首轮覆盖，阶段⑤ 候选验收时按同一 tgz 摘要重跑；
- **V6/NVIDIA**：真机签收窗口已裁（2026-12-04 18:00 后 GPU 私放）——具体验证项与 Mac 端协调后在该窗口执行，非 GPU 类验证不受限；
- npm `0.0.0-stage` 占位版本删除须用户经 npmjs.com 以 OTP 执行（granular token 受限），待办在用户侧；**销项（2026-12-20，用户裁决）：明确不做，本待办关闭**；
- 监测机制：小时级 cron（每小时 :23 档）盘点远端进展，有变化快扫+回填，无变化简报。

## NVIDIA 窗口基线取证（2026-12-04 18:07，G1–G4）

用户窗口（18:00 后 GPU 私放）内按 Mac 端清单完成**阶段③ 迁前真机基线取证**（全只读，红线零触碰；
证据 `~/tmp/af-gpu-baseline-2026-12-04/`，含 README 档案：命令全文+退出码+验收）：

- **G1 ✅** GPU 地面真值：1× RTX 5090 D（32607 MiB），驱动 SMI 615.71.09 / CUDA UMD 13.4，实测 **P8 空闲**（3% / 24.27W / 桌面占用 478 MiB）；
- **G2 PASS（含差异说明）** IF 现网对账（仅 GET，网关=127.0.0.1:8999 pid 3413906）：IF 自报 `gpu_mode=idle` + 活跃服务仅 bge-m3（:11441 CPU 态）↔ 实测一致；IF 自记 baseline_mb=512 ↔ 实测 478 吻合；**差异：IF v7.12.47 管理面不暴露 GPU 清单（数量/型号/显存）与引擎级占用明细**——阶段③ 设备块迁移对照基线现状；
- **G3 ✅** 引擎/模型盘点：docker 镜像已装未跑（sglang×3 / vllm-ascend / kimi-lite / ninfer×3），llama-server 挂 bge-m3 嵌入模型监听未持卡；IF 状态只读副本落档（model_pools.yaml 600 权限保留，仅本地）；
- **G4 ✅** 设备持有者：仅桌面会话进程，**无推理引擎持卡**（空闲/独占态基线，窗口独有）；
- 口径重申：本批为**基线证据**，不构成任何 AF 能力签收；AF 侧 NVIDIA 真机签收待 ③-2/③-3 代码存在后另报窗口。
- **窗口后段（20:12）**：空闲态复测**无漂移**（478 MiB / 0% / P8 / 20.43W，与 18:07 同包络）。同晚 #31 另记 **AF 推理路径真机签收 PASS**（0.1.2-rc.1 经 IF NInfer Qwen38-27B-TXT NVFP4 引擎 11 步——引擎所有权保持 IF、AF 以其为 upstream，覆盖推理路径+共存边界；**引擎生命周期仍属阶段③-2 不在范围**；该执行非本台账会话所跑，本机留 `~/tmp/af-nvidia-acceptance.sh`，与本批基线取证口径各自独立）；#32 已推 `v0.1.2` tag（provenance 一次性发布门就绪，publish 走 workflow_dispatch 待触发，npm 仍 0.1.1）。
- **对 Mac 端三项文档收尾的裁决（2026-12-04 20:2x，ssh 通道中断改由本台账留痕）**：全部批准——① #15 分支补提交本地新版 migration-baseline.md（含 A10 行）+ migration-review.md（A07 条款）；② AGENTS.md 单独 docs 小 PR；③ 合并顺序 #15 → #17 → #16（本台账最后合）。Mac 端 gh GraphQL 401（keychain 锁定）待用户解锁后执行。
- **上条裁决的 Mac 端执行回执（2026-12-05 凌晨；含一处执行偏差订正）**：三项全部完成——① #15 补提交 `4ad34c4`（baseline A07 改写引槽位12契约 + 新增 A10 行 + 待裁决段同步；review 增 A07 条款）；② AGENTS.md 经 #36 小 PR 合入（`04562068`）；③ 合并序履行：#15（`ced2b6f2`）→ #17 → 本台账最后合。**执行偏差订正**：#17 合并前漏了把 base 从叠加栈重定向到 main，合并提交 `d50166df` 落在其 base 分支 `docs/migration-architecture-baseline` 上、随该分支删除成孤儿，净差未上 main；净差（slot-12-config.md，与 #17 head 树逐字节一致）经 #37 重落 main（`ed79febb`）——现 main 已含全部四篇（baseline/review/slot-11/slot-12），相对链接闭合。过程留痕：#15/#17 基座陈旧（PR #33 修复前的短 SHA ci.yml）首轮 CI 红，按 Update branch 惯例合并 main 刷新（`7851174`/`93cecf6`）后 CI 全绿再合；gh GraphQL 401 未解（keychain 仍锁），全程 REST + token 文件完成，未阻塞。叠加栈 PR 规程备忘：合并前先 PATCH base → main。
- **0.1.2 正式发布 + registry 冒烟 PASS（20:55–20:57）**：用户批准发布后 npm `latest=0.1.2`；vince-pc 从 registry 下载原件 SHA256 `98ec4eb5…c439b5`（57,652,192 bytes）与已验收原件**逐字节一致**、provenance attestation（SLSA v1）在位；隔离 HOME 冒烟 install→start→healthz→status(version 0.1.2)→stop 全过，9200 释放无残留（证据回填 #32）——阶段⑥「从 registry 安装再做冒烟」在 Ubuntu 侧落地。

## 原需求项收编（R1–R6 → 现状，2026-12-03）

| 原 ID | 现状 |
|---|---|
| R1 伺服路由开关 | **已落地**——IF 侧岛注册已随槽位合至 10（IF #161–164），伺服机制由 IF 承载 |
| R2 9180 隔离实例 | **待核**——岛已进 IF main，9180 隔离验证记录未见；归入 A09 各槽验收口径复核 |
| R3 端口落位 | **已落地**——见上表实测 |
| R4 Node 钉 | **已落地**——根 `engines >=22`（origin/main 实证）+ `.nvmrc` 22；本机无 nvm 不阻塞（见实测） |
| R5 双端测试口径 | **有效**——并入上表职责行 + migration-review 验收回填纪律（方案、合并、生产生效是三件事） |
| R6 事实源归属 | **已被冻结裁决覆盖**——过渡期契约单源 = IF `api-spec/openapi.yaml`（A02：过渡期 IF 只留一个可编辑契约源），网关吸收完成后随迁本仓 |

## AtlasInfer 首期环境前置核对

依据 [本地推理首期方案](sdd/local-inference-phase-one/plan.md) 的 P2/L01。2026-12-27 在 Linux 验收机只读复核平台和工具版本，作为选镜像前的宿主输入。未启动容器或加载模型。

| 核对对象 | 观测或待验 |
| --- | --- |
| 宿主与驱动 | Linux x86_64，NVIDIA GeForce RTX 5090 D，驱动 615.71.09。上文 2026-12-04 记录的 CUDA UMD 13.4 是驱动侧历史值。 |
| 容器工具 | Docker Engine 29.1.3，NVIDIA Container Toolkit CLI 1.20.1。 |
| AtlasInfer 制品（2026-12-31 静态核实） | 沿 `0.2.x` patch 线候选 **`atlasinfer:0.2.26-sm120a`**（本地 OCI ID `sha256:a6394e33e37899c27b9798b46a4280e2119618615767726b4472bed46755243d`、`ORIGIN.json` `version=0.2.26`/`cuda_arch=120a`、`NVIDIA_REQUIRE_CUDA=cuda>=13.0`、`atlasinfer-serve --version` 实测 `0.2.26+0015d7881 (nvcc 13.1.115, 120a)`、`--config FILE` 启动配置支持已核）。无 `0.3.0` 版本线。 |
| Linux 候选模型制品（L01，脱敏） | 候选 A：`Muse-Glimmer-1.5-30B-NVFP4-ninferall-v4.ninfer`（`19,305,465,860 B`，单文件 v4，SHA256 `8233f24ad7c3e6c3572f78cb4946a2f8f8c2b12426ab5721e39ef08fc0de86da`）；候选 B：`qwen4-35b-a3b-nvfp4.ninfer`（`22,479,520,512 B`，SHA256 `b867f5769ab52645f2cc30ce19624e69e9f581612781c2ed72e32626c993902f`）+ 外置 PLE `Qwen4-35B-A3B-ngram-table-BF16-ninfer-v3.ninfer`（`40,960,921,600 B`，SHA256 `2dae82829102881527d4f8401146638d121c784cdbd622dd7661d9a6ae3d5c7b`）。宿主绝对路径仅留本地证据。 |
| P2 真机门槛与工作站实测注记 | 2026-12-31 真机实查：Ubuntu Wayland 桌面进程（Chrome/GNOME/dsh 等，12–221 MiB）在驱动 `615.71.09` 下会出现在 `nvidia-smi --query-compute-apps=pid,gpu_uuid`；同时实测捕获 `0.1.70` 两处真机缺陷（`engines.py:466` 误用 `uuid` 字段、`device_contract.py:597` 停机后未回查 `HostConfig.PortBindings`），纳入 `0.1.71` 修复后再跑 L01/L02 真机容器窗口。 |

## Mac M01 本地推理前置核对（2026-12-31 实测）

依据 [本地推理首期方案](sdd/local-inference-phase-one/plan.md) 的 P2/M01 与 `#258`（Mac 默认约 4B 参数当代 SOTA 聊天模型）。2026-12-31 在 Mac arm64 验收机完成隔离实测（独立回环端口，零触碰生产实例；本地绝对路径仅留本机作业目录）：

| 核对对象 | 实测结果 |
| --- | --- |
| 宿主与统一内存 | Darwin `arm64`，Apple M3 Pro，物理统一内存 `38,654,705,664 B`（36 GiB）；`llama-server --list-devices` 实报 `MTL0: Apple M3 Pro (28753 MiB, 28753 MiB free)`。 |
| 候选运行时二进制 | `llama-server`（Mach-O 64-bit arm64 + `libggml-metal.1.0.0.dylib`，`version: 1.0.0-dev (build 12361, commit 951d465f5)`，AppleClang 21.0.0），二进制 SHA256 `685941b8df982e4e205fd20492f9aaa9418f2d1224ba3d311a686abd0edb0439`。 |
| 候选 4B 聊天模型 | `Qwen3-4B-Q4_K_M.gguf`（`2,497,280,256 B` ≈ 2.33 GiB），SHA256 `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`。 |
| Metal 隔离冒烟实测 | 加载耗时 ~1.3s，`/health` 200、`/v1/models` 广告别名 `qwen3-4b-q4km`、`/v1/chat/completions` 实测 `prompt 207.21 tok/s` / `decode 41.18 tok/s`；运行时 `ps` RSS `2.72 GiB`、无特权 `footprint -p <PID>` 实读总 Footprint `430 MB`（含 `Owned physical footprint (graphics) 68 MB`、`IOAccelerator (graphics) 4784 KB`）；`SIGTERM` 后进程干净退出。 |

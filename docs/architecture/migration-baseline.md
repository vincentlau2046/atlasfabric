# AtlasFabric 端到端迁移：架构诊断与优化清单

**裁决与现状不是一回事。** 已定目标是一个 npm 产品：用户安装 AtlasFabric，即可启动控制台与有状态推理网关，不必检出、安装或运行另一个 InferFabric 产品。内部可以保留 React、Python 和平台适配器。采用渐进迁移，不做两套长期并行的产品。以下优先级与技术路线是诊断建议，不是发布、改数据、动真机或归档许可。

**取证基线（2026-12-03）**：AF = AtlasFabric 功能链头 `fb13e8a`（当时 `origin/main` 为 `4e5ad33`，不把功能分支算作已发布）；IF = InferFabric `origin/main` `8c9f490`。证据来自源码、路由注册、包清单、构建流程及既有测试定义。未安装产品、运行测试、采集性能或操作真实引擎；下列验收都是**待执行**的，不是结果。路径以 AF/IF 仓根为起点。

## 交付边界

| 边界 | 今天谁负责 | 迁完后的约束 |
|---|---|---|
| 安装与启动 | AF 有 UI 库和私有控制台；IF 提供真正的网关 | 用户只面对一个安装物、一个启动入口、一个产品版本；不在安装时克隆旧仓，也不把 UI 库改名当成迁移 |
| 浏览器与管理 API | AF 页面借用 IF 的导航、事件和样式；请求同源管理 API | 页面、壳、静态资源与 API 契约归同一产品；浏览器只提交用户意图，网关拥有配置写入权与控制面校验 |
| 网关与机器 | 运行态、引擎进程和本机数据由旧网关管理 | 业务能力迁入 AF。系统驱动、可选引擎和模型是明确的平台前提，而不是第二个产品；旧新实例不并发管理同一设备或写同一份数据 |

## 活清单

优先级针对**所在窗口**：P0 = 不解决不能通过该阶段验收；P1 = 经过该边界时应解决；P2 = 先测再决定，不阻塞无关槽位。每项状态均为「开放」；“保留”表示现有设计正确、迁移中要守住，不表示存在生产故障。每次迁移用[同一审视规则](./migration-review.md)更新原 ID，不另立平行清单。

| ID／窗口 | 已核实的证据与后果 | 建议与关闭条件 |
|---|---|---|
| A01 · P0 产品发布 | AF `packages/console/package.json:2–18` 为 private；`packages/atlasfabric/package.json:6–21` 导出 UI 源码和样式，无网关程序入口。`scripts/dist-sync.sh:15–30` 把 dist 复制到隔壁 IF；`.github/workflows/ci.yml:3–26` 的标签任务测试、构建，不发布产品。 | 分开记录「兼容前端工件」与「端到端安装包」。由干净环境只装打好的产品 tarball，启动网关及完整控制台，完成一次可核验请求，安装目录中没有旧仓路径依赖，再谈产品发布。不要悄悄改变已有 UI 库使用者的入口。 |
| A02 · P0 路由契约 | IF `inferfabric/proxy/handler.py:421–426,474–479` 的模型池族有 **6 GET + 5 POST（10 个路径）**；`api-spec/openapi.yaml:2541–2564` 仅描述 1 项。`components/schemas.yaml:2336–2338` 把 `raw` 写成字符串，AF 生成类型也是 `raw?: string`；IF `model_pool/admin.py:61–87` 实际序列化为配置对象或 `null`，同次读取 revision。文案写 PUT，实际写入为 POST。 | 槽位 11 先用后端用例固定真实协议，再补缺的 **10 个操作**、纠正既有 GET，生成类型并校验无漂移。过渡期 IF 只留一个可编辑契约源；AF 用可追溯的生成物，不手抄第二份。随网关迁移整块移交源与生成命令。 |
| A03 · P0 模型池写入 | IF `inferfabric/model_pool/admin.py:90–122,197–278` 已分开静态校验、全量配置更新与字段级开关；`dashboard/js/model-pools.js:1506–1577,1580–1594,1794–1845` 保护草稿、迟到预览和修订冲突。AF `src/api/models.ts:36–59` 和 `src/api/cloud.ts:421–468` 各有一条同一 GET 的消费路径。展示投影不是编辑基底。 | 保留服务端原子写入。在 AF 共享读取与线协议，各页保留自己的投影；编辑只用同代 `raw + revision`。验收：两个编辑方冲突不覆盖；未知配置字段保留；旧预览不启用新草稿；开关不回传全量配置。 |
| A04 · P1 路由／壳订阅 | IF `inferfabric/dashboard/js/store.js:117–123,443–446`：订阅已有值会立即回调，`on()` 返回删除该回调的函数。AF `packages/console/src/vite-env.d.ts:13–17` 却写为 `void`；`src/islands/cloud.tsx:41–57,69–81` 没有消费返回值。常驻岛不等于已发生生产泄漏，但重新挂载会有残留回调的风险。 | 新的路由宿主适配层先使用已有清理函数，不新增 `off()` 或全局总线。测首次订阅、卸载、重挂与一次刷新各触发几次；其余旧岛在壳迁移逐个收口。 |
| A05 · P0 独立控制台 | AF `packages/console/src/App.tsx:1–8` 整页入口还是骨架；真正面板被装进 IF `inferfabric/dashboard/__init__.py:71–92,228–287` 的 HTML/CSS/JS。`monitor.js` 的认领交互、共享弹窗、图标、图表、遥测带都不是面板编译通过即可替代的。`IFF_DASHBOARD_DIST=1` 只选择整页文件，不会组出完整应用。 | 壳迁移时一次明确每项资源的所有者、兼容期与删除条件。无 IF 文件时打开全部六区，验证深链、回退、键盘、四视口双主题及依赖壳的交互；只看到骨架或健康 200 不算通过。 |
| A06 · P0 运行时分发 | IF `pyproject.toml:9` 要求 Python ≥3.10；`inferfabric/proxy_manager.py:29–33` 会从仓相邻 `_deps` 注入依赖，`platform/probe.py:52–69` 在 Mac/Linux 分别依赖系统工具。另有一处静态接线缺口：`engine_adapter/vllm.py:54–64` 的 Docker 路径调用 `start_vllm_docker`，`process_manager/vllm.py:150` 有实现，但默认 `process_manager/facade.py:154–170` 未转发；`tests/unit/engine/test_engine_adapters.py:247–260` 的非约束 mock 不验证该门面。未据此推断现网故障。 | 按操作系统区分必备控制面依赖和可选引擎／驱动，版本可重现；不靠开发机 `_deps` 或另装 IF。先用真实适配器和真实门面、只替换底层启动器，区分 Docker 与非 Docker 分支；发布验收分开记录网关可用、引擎缺失有说明、指定引擎真机可用。 |
| A07 · P0 存量数据／切换 | IF `inferfabric/config.py:37–54` 的状态根与模型定义根独立，并兼容旧环境变量；`db.py:96–141` 的状态库和请求日志库都用 SQLite WAL、各自迁移。`packs/config_gen.py:62–85` 写受管模型与二进制绝对路径，`process_manager/llama_cpp.py:109–126` 校验二进制必须在包目录。改默认目录或仅复制 `.db` 不等于迁完。 | [槽位 12 已定配置与模型库边界](./slot-12-config.md)：配置统一，模型库原地只引用；启动迁移与显式旧源导入分开。用临时双根和独立合成模型库演练：关旧写者、验证数据库和包身份、重复导入不重复登记；屏蔽旧配置后可用，回退不碰模型。验收尚未执行。不得放松路径校验、把用户密钥打进 npm 或让两版抢写同一数据。 |
| A08 · P0 网关接管（保留正确行为） | IF `inferfabric/cli.py:130–149`、`proxy_manager.py:581–600` 均能发起模型切换，最终走 `manager.py:535–550` 的互斥和 `gpu_lock.py:29–52` 的宿主锁；`state.py:220–244` 的登记、`manager.py:627–653` 的健康视图、`gpu_state.py:264–281` 的现场对账不是一个布尔状态。`steering/constitution.md:22` 冻结转发核心。 | 复用一套生命周期与设备锁；不要为 npm 启动器另写一套调度，或因旧新服务端口不同就认为能共管一张卡。分别验 CLI／HTTP 同时切换只启动一次、已登记但已死、加载占卡但未就绪及对账恢复；占用未知不当空闲。保留管理面门禁与数据面双协议语义；转发冻结路径不在本轮优化范围。 |
| A09 · P1 各槽验收／P2 性能 | AF `packages/console/package.json:18` 的类型再生成直接引用相邻 IF；`packages/atlasfabric/src/tokens.parity.test.ts:19–37` 在无相邻 IF 时跳过。IF `steering/atlasfabric-plan.md:138–143,212` 要求路由大页验证；`tests/interactive/test_model_pools_browser.py:392` 起已有真实交互场景。 | 每槽既列必须保真的用例，也列它是否借用了宿主。壳／发布阶段在无相邻 IF 的环境验证实际产物与关键检查不跳过；按能力区分无 GPU 冒烟与真机签收。路由先记录长候选列表、轮询请求数和焦点，再决定是否需要虚拟列表，不预先许诺性能收益。 |
| A10 · P1 测试隔离（岛测试挂载／订阅残留） | 2026-12-03 全链一例 flake，双端定性为测试隔离债，非产品缺陷。岛测试清理自备但各自为政：10 个岛测试文件均有文件内清 `window.tabRenderers`／store 残留（如 `src/islands/models.test.tsx:67–74`），但 9/10 以 `innerHTML` 清场、不 `root.unmount()`（仅 `src/islands/routing.test.tsx:182,189` 段3 补了显式 unmount）；`src/test-setup.ts:1` 仅引 jest-dom，无全局兜底；注册断言依赖 act 时序、未包 waitFor（如 `models.test.tsx:81`）；`src/islands/requests.tsx:19` 仍写「legacy store 无 off——岛与页面同生命周期，不退订」，与 A04 已核实的 `on()` 返回退订函数（`store.js:117–123`）矛盾。 | 槽位11 测试收口内落：① 岛测试 teardown 补 `root.unmount()`；② `test-setup.ts` 增全局 afterEach 清 `tabRenderers` 与 store；③ 注册类断言统一包 waitFor；④ 按 A04 契约改写 `requests.tsx:19` 过时注释；⑤（可选）pre-A04 旧岛补退订，随 A04 壳迁移逐个收口、不阻塞本项。关闭条件：①–④ 合入后全链（单测+e2e）连续三轮绿。 |
| A11 · P2 依赖审计（dev-only 漏洞面） | 2026-12-05 双机 npm audit 复核（npmjs 源）：生产依赖（`npm audit --omit=dev`）**0 漏洞**；3 项发现全在 devDependencies——`@vitest/mocker` moderate ×1、`tinypool` critical ×2（vitest 线程池传递依赖），修复路径 = vitest 5（breaking）。用户安装产品时 npm 本就不装 devDependencies，dev 面不进产品工件，不构成产品漏洞面。 | 不阻塞发布与合流，不单独开窗；修复与 A10 测试隔离收口同窗处理（同属测试基建）：vitest → 5 升级按 breaking 走独立 PR + 全链回归（单测 + e2e），随升级消除 tinypool／@vitest/mocker 旧版暴露。关闭条件：vitest 5 合入后 dev 面 audit 无 critical，或残余项另有裁决记录。 |
| A12 · P1 能力包交付断层（框架引擎未包化 + AF 包目录空） | 2026-12-07 取证：IF `inferfabric/packs/`（catalog/installer/supervisor/sandbox/managed_runtime/store）对 `ninfer|vllm|sglang` **零引用**——框架引擎（`engine_adapter/{ninfer,vllm,sglang,comfyui,asr,tts}.py` + `process_manager/`）与包运行时（packs 自带 supervisor）双轨并行，包化从未覆盖框架引擎；Mac 现网 `~/.inferfabric/packs/` 已装真实包 `llm.qwen3-4b-instruct-2507@1.0.0`、`embedding.bge-m3@1.0.0`（`<id>/<ver>/{manifest.yaml,models/,runtime/}`，state.json 记 GPU ownership）；vince-pc 生产主力引擎（NInfer Docker :8007）走 model_pools 框架路径；AF 侧 `packs_catalog.json` 仅 `llm.stub-echo` 演示包、`engines.py` 仅 `subprocess.Popen(argv)` 无 Docker 发射、④ 导入域无已装包清单。 | 保留 AF 单轨桥（manifest→engines.json→既有生命周期，优于 IF 双轨）为统一入口；真实 catalog（llm/embedding 同型条目，模型库原地引用）+ Docker 发射能力 + NInfer 包化纳入 [0.1.x 完成路线图](./atlasfabric-0.1.x-completion.md) 0.1.9；已装包清单导入域纳入 0.1.8；vllm/sglang/asr/tts 包化延期 0.2.0 候选。关闭条件：两端现网在用能力（Mac 包交付 + vince-pc NInfer）在 AF 均有等价交付路径且验收证据齐备。重审窗口 = 0.1.8/0.1.9 验收 + 0.1.12 收官审计。 |

> 文件缩写：表中 AF `src/...` 位于 `packages/console/`；IF `components/schemas.yaml` 位于 `api-spec/`，`model_pool/...`、`dashboard/...` 位于 `inferfabric/`。

## 状态校准（2026-12-17，v0.1.40 台账刷新——逐项对照 origin/main 3332375 实况）

| ID | 状态 | 依据/窗口 |
|---|---|---|
| A01 | **已关闭** | 0.1.x 发布链 SOP 化：npm `@atlaswork/atlasfabric` 双端验收（tar 层判据）+干净环境装机 start-then-check 四态三验（0.1.39 实证）；单安装物含网关+控制台 |
| A02 | **已关闭（0.1.44）**：AF 原生域契约源裁决落地——`docs/architecture/af-native-api-contract.md` 单一事实源（pools/diagnostics/oauth/quota/config/metrics-daily+providers 族逐端点：方法/门/语义/实现锚点）+ 防漏登钉 `test_af_native_contract.py`（源码分派字面提取 ⇄ 文档登载集双向比对，方法列同钉） | IF 冻结（8c9f490）；providers-contract v1.7 与 slot-11/12 各管其面；新增 AF 原生端点未登载即红 |
| A03 | **已关闭** | 0.1.35 Q03 池写面 + provider-models 单写口校验前置 fail-closed（0.1.40 #163）+ PoolsWorkbench 同代 raw+revision |
| A04 | **已关闭（0.1.41）**：旧岛退订尾巴随 islands/* 下线核销（#169 f97c6ab 删 src/islands 21 文件+vite-env 岛桥死声明；退订面不复存在） | grep 全仓零 islands 残留；tsc/vitest/build 绿 |
| A05 | **已关闭** | console 独立整页应用（六工作台 + e2e 四视口×双主题门禁）；网关伺服 dist |
| A06 | **已关闭（0.1.47 终审计）**：AF 产品单轨分发常态运行 0.1.40–0.1.47 七版（vendored runtime + 确定性构建 + 隔离装机 start-then-check 门禁每版必过；0.1.44/45/46 probe 回执在案）；IF `_deps` 相邻注入面随 IF 冻结失效（AF 无此路径）；Docker/非 Docker 分支由真实适配器+真实门面测试覆盖（test_block9_s3_docker_spec 等），无静态接线缺口残留 |
| A07 | **已关闭（0.1.47 终审计）**：槽位 12 边界裁定维持（配置统一、模型库原地只引用）；双根隔离演练落地 `test_a07_dual_root_drill.py`（临时双根导入登记/重复导入幂等 noop/屏蔽旧源新根独立可用/回退不碰模型库 3 例全绿）；导入面幂等由指纹状态内建（二刷 noop 实证） |
| A08 | **已关闭（转常规约束）** | 保留语义转门禁/评审常规：Q04 引擎生命周期 0.1.36 + Q37R 锁纪律 0.1.39 + 双协议 parity 钉 |
| A09 | **已关闭（0.1.46）**：性能记录尾巴随 perf-baseline.py 落地——包体/首屏 API 数/轮询开销/长列表/RSS/SSE 代理延迟/SQLite 七节实测基线（docs/architecture/perf-baseline-0.1.46.md）+1h soak 门禁 PASS；路由长候选列表实测（SQLite api100@10k=10ms 级）虚拟列表无需引入（记录结论，不预许诺收益） | 无相邻 IF 环境验证 = console 独立后常态 |
| A10 | **已关闭（0.1.41）**：岛测试隔离债随 islands/* 下线核销（①teardown/②全局兜底/③waitFor/④过时注释四项主体随目录删除消亡；test-setup 保持 jest-dom 现状）——#169 第一轮全链绿（vitest 343 例+e2e 48 例+tsc/build 0 错）；三轮绿关闭条件：发布链 CI+后续版本复验累计 | 实现证据 #169 f97c6ab |
| A11 | **已关闭（0.1.47）**：vitest 3→5.1.2 升级落地（console+ui-kit 全链回归 387+14 passed/e2e 128 passed/jest-dom 匹配器 vitest5 形态适配）；`npm audit --registry=npmjs` **0 vulnerabilities**（dev 面 tinypool critical/@vitest/mocker moderate 随升级消除，关闭条件达成） |
| A12 | **已关闭（0.1.47 终审计，用户工单 39cc 裁决）**：两端现网能力在 AF 的等价交付路径已验收——包运行时桥（manifest→engines.json→生命周期）+ NInfer Docker 生产主力路径 0.1.38 起七版在用（vince-pc 生产随升 0.1.44 实证）；AF packs_catalog 合成演示包 + ④ 导入域已装包清单（importer preview_packs/apply_packs 在案）；vllm/sglang/asr/tts 包化残面按工单裁决记入 0.2.0 候选（非 0.1.x 交付面） |

## 决策与发布顺序

0. **IF 冻结（2026-12-03 用户裁决）**：InferFabric 仓冻结、不再迭代；已获准的契约对账与迁移配套 PR 为冻结例外；吸收源 = 冻结时 main（8c9f490 起），生产锚定 v7.12.47。
1. **当前：**完成基线和[槽位 11 迁前审视／设计草案](./slot-11-routing.md)（三裁决点已获准）。契约补录、类型修正与 UI 策略都要有回归例；不因旧前端链合并就打产品 tag。
2. **前端独立：**先保住管理操作的语义，再收六区壳及剩余资源。过渡时保留原宿主逐页回退；不要先删除旧页或把全页 dist 指到骨架。
3. **后端吸收：**按能力迁，不按文件数量迁。先确定运行依赖、数据所有权和引擎边界，再在隔离环境形成“一个安装物启动界面和网关”的最小闭环。尚未迁入的能力逐项标记，不以这个闭环代替完整发布。
4. **发布／归档分两次验收：**产品发布前，检查包内容白名单（不含运行数据、密钥、真实配置），在无旧仓/旧服务的干净机器安装、启动、浏览、经网关请求受控上游、停止再启动；分别取得 Mac/Linux 适用用例及获准的硬件证明。归档还要求旧能力/CLI/API/数据逐项替代或有明确退役裁决、升级与回退演练通过、下游不再从旧仓取依赖、文档与部署交接完成。生产切换与归档由用户另行授权。

**待单独裁决，不挡路由文档设计**：已有 npm 名称与使用者如何过渡；Python／本机依赖的分发方式；执行真实存量接管和生产切换的窗口。槽位 12 的配置与模型库归属已经裁决，实际迁移与回退仍待隔离演练。当前不选新的公有包名，不复制整仓，不拆微服务，不改对外鉴权或转发策略。

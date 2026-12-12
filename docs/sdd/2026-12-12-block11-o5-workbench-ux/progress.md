# SDD ledger — plan: 块11 O5 Console 工作台重塑（0.1.22；接块10 O4 ledger）

设计状态：**草案 v1（2026-12-12，vince-pc 执笔；设计稿=Mac 定稿 [o5-webui-workbench-design.md](../../architecture/o5-webui-workbench-design.md)（用户逐项确认），本 ledger 为任务分解与审视；待 Mac 对分解评审）**｜
裁决依据：设计稿（上位 D1–D7）+ 用户 2026-12-11 交接指令｜
范围：六区四字工作台重塑 + tokens.css 双主题贯通 + 旧路由重定向 + 三项后端缺口（packs_catalog 平台条目/deploy_wizard 宿主感知/metrics 分窗与 by_pool + engines params 透传）｜
非目标：旧 islands 删除（暂留至切流归档）、MLX/Metal 实装（M1）、私有协议接入、引擎新生命周期语义｜
回退动作：patch 位回退（前端为增量重写+路由兼容层，后端缺口全部为可选增量字段）；upgrade.py 链不动。

## 一、迁前审视（migration-review.md §1）

### 基线与范围
- **源/目标仓 SHA**：AF `origin/main` `2d880c7`（0.1.21 已发布，O1–O4 已合）；IF 冻结零触达。
- **边界一句话**：用户在控制台经六个四字工作台完成「看态势→控池→管本地推理→接云端→看用量→设系统」全部高频任务，双主题贯通、宿主硬件自动感知。
- **输入**：既有 12 岛与全部管理 API（零新契约面，by_pool/by_model 为只读 metrics 增量）、/api/gpu host_profile（O3）、O4 余量面、device.py。
- **输出**：console 六工作台 + ui-kit 控件补齐 + 主题切换；gateway：packs_catalog 条目、deploy_wizard 感知、metrics 分窗/by_pool、engines params。
- **状态写入者**：前端零后端写面扩张（全部走既有管理 API；池切主走 CAS PUT 既有）；engines.json params 走既有 PUT /admin/engines 校验链。
- **外部依赖**：无新（Playwright 归 Mac 验收面）。
- **必须保留的失败行为**：CAS 冲突 409、池冷却语义、声明≠运行值契约（需重启徽标）、旧 islands 对旧宿主可用。

### 逐项过清单（migration-baseline.md @2d880c7）

| 清单 ID | 现状证据 | 本次处置 | 影响与验收口径 |
|---|---|---|---|
| A05 独立控制台（baseline:25） | 12 岛堆砌（islands/ 14 文件）、浅色硬编码、O1-O4 能力未呈现 | **纳入（本块主体）** | 12→6 工作台收敛 + 旧 Hash 重定向 + islands 暂留。验收：vitest 全绿 + tsc/eslint 0 错 + cssIntegrity + Playwright 四视口×双主题（Mac）+ 深链/键盘/Esc 抽屉/剪贴板 |
| A09 各槽验收（baseline:29） | Playwright 门禁归 Mac | **纳入** | 双端同制品 e2e（product-e2e 回归）+ Mac Playwright 视觉交互门禁 |
| A06 运行时分发（baseline:26） | deploy_wizard 仅 nvidia-smi 探测恒列四选项（deploy_wizard.py:15-30） | **纳入（缺口 2）** | 接 device.py 宿主画像：darwin→统一内存状态+MLX/llama_cpp 突出+Linux CUDA 容器屏蔽；linux→CUDA 路径+适配标注。验收：双平台单测 |
| A12 能力包断层（baseline:32） | catalog 4 条目（darwin 仅 docker 占位 darwin-stub） | **纳入（缺口 1）** | darwin 原生进程形态合成占位条目（MLX/llama.cpp Metal，platforms darwin+内存预算，实装 M1）与 linux CUDA 区隔；前端默认本机兼容过滤+「显示非当前平台」复选。验收：catalog 单测 |
| A07 存量数据（baseline:27） | engines.json CAS+完整性侧车 | **纳入（缺口 4）** | spec 可选 `params:{ctx_size,batch_size}` 结构化校验+启动器模板占位符 `{ctx}/{batch_size}` 透传；向后兼容（无 params 行为不变）。验收：校验/透传/兼容三 RED |
| A02/A03 池契约（baseline:22-23） | O1 已收 | **不适用（消费面）** | 切主走 CAS PUT 既有；by_pool/by_model 为只读聚合增量（A02 无新写契约） |
| A08 网关接管（baseline:28） | O3 已收（生命周期/idle_timeout） | **不适用（消费面）** | 本地推理台操作全部映射既有 API（start/stop/switch/sleep）；零新生命周期语义 |
| A10 测试隔离（baseline:30） | 块6 全局 afterEach 已落 | **纳入（随重写）** | 新工作台测试一律 unmount+waitFor+既有全局复位；旧岛测试不动（暂留） |
| A01/A04/A11 | 构建审计/宿主订阅/依赖审计 | **不适用/保留** | 前端零 gateway 依赖变化；A04 契约随新组件遵守（on() 退订消费） |

### A07 持久配置 PR 检查（slot-12 契约）
- engines.json `params`：用户经 PUT /admin/engines 写（既有唯一链）、engines.py 读透传；可选字段缺省行为逐字节不变；CAS/完整性侧车不动。
- packs_catalog.json：仓内预设文件（安装域既有读面），条目增量为合成占位（脱敏红线）。
- 失败/回滚：params 校验失败 400 不落半态（CAS）；前端回退=patch 位回退（路由兼容层保证旧链接可达）。

### 停止条件核查
不触 IF 仓；不改宿主外部文件；不破坏 CAS/upgrade 链；旧 islands 不删。**无阻塞。**

## 二、方案（migration-review.md §2）

**推荐做法（S1–S8）**——设计稿即规格，本方案只定落点与顺序；**备选** = 渐进改造旧岛，**拒**：12 表信息架构与六工作台正交，改造即重写且留双份导航债。

- **S1 缺口1**：packs_catalog 增 darwin 原生合成占位条目（`llm.mlx-synth`/`llama-cpp-metal-synth` 形，platforms:["darwin"]+内存预算字段）+ linux CUDA 条目描述区隔标注。RED：catalog 校验/平台门禁既有用例扩展。
- **S2 缺口2**：deploy_wizard 接 device.py（`host_profile()`）——darwin 分支：统一内存可用预算 + 推荐 llama_cpp/mlx 原生、屏蔽 docker CUDA 框架；linux 分支：现状 + 适配性标注。RED：双平台参数化单测（device 画像注入）。
- **S3 缺口3**：observability.py `WINDOW_SECONDS` 增 `day|month`（兼容保留 1h|7d|24h|all）；`/api/metrics` 增 `by_pool`（基于 pool_summary 列：总请求/端到端成功率/主力直达 vs 兜底/p50/p95/TTFT p50/Tokens）与 `by_model`（物理落点：调用/错误/Tokens 三桶/p50/p95/TTFT）。RED：聚合窗口/分维度独立性（同请求数据两表数字可不同——严禁混同，R-O5-6）。
- **S4 缺口4**：engines spec `params:{ctx_size,batch_size}` 可选结构化校验（int>0）+ 启动器 argv 模板占位符 `{ctx}/{batch_size}` 替换（无占位符则不注入——不强行改 argv）；无 params 行为逐字节不变。RED：校验/透传/兼容三件。
- **S5 视觉系统**：console/main.tsx 引 tokens.css + body 令牌绑定 + shell.css 硬编码清扫 + 主宽 1280px（var(--main-max)）+ ui-kit 补 `.af-input/.af-select/.af-switch/.af-drawer(Esc)` + tabular-nums + 侧栏主题切换（localStorage + dataset.theme）。验收：cssIntegrity + 快照/组件测试。
- **S6 骨架与路由**：六区导航（网关总览/模型池控/本地推理/云端接入/用量观测/系统设置）+ 旧 Hash 重定向映射（models/packs/wizard→local；routing→cloud；requests/anomaly→usage；security→settings）+ islands 暂留不删。RED：重定向表逐条。
- **S7 六工作台**（每台一 commit，可两 agent 分片）：总览（硬件遥测条/一键接入/近 1h+7 天趋势+今日分布）→ 池控（Switchboard/行内切主 CAS/编排抽屉/Dry-Run）→ 本地推理（Master-Detail/参数表单/需重启徽标/平台过滤目录）→ 云端接入（Master-Detail/预设快添/可路由模型勾选）→ 用量观测（三窗切换/余量卡片/by_pool+by_model 双表/异常+轨迹展开）→ 设置（密钥合一/三协议试验台/高级折叠）。
- **S8 验收**：vitest/tsc/eslint/cssIntegrity + product-e2e 双端 + 0.1.22 三镜像+双 CHANGELOG + Mac Playwright（接力 ping）。

**失败语义**：S4 校验 fail-closed；S6 重定向层纯客户端；S7 全部消费既有 API 错误面（无新错误码）。
**复用面**：/api/gpu host_profile（O3）、O4 余量面、O1 双入口/CAS、device.py、ui-kit tokens、块6 测试隔离规约。

## 三、Rulings（草案期）

- **R-O5-1（信息架构）**：六区四字名与路由按设计稿定稿（supersede D7① 的「5 大工作台」表述——Mac 定稿为准）；旧 Hash 重定向映射按设计稿 §1 表。
- **R-O5-2（旧岛暂留）**：`src/islands/*` 文件暂留不删（旧 IF 宿主兼容），新工作台不走 islands 机制（新组件树）；删除归档后置裁决。
- **R-O5-3（params 形态）**：`spec.params:{ctx_size:int>0, batch_size:int>0}` 结构化可选字段 + launch.argv 模板占位符 `{ctx}/{batch_size}` 替换双支持；无占位符无 params → argv 逐字节不变。
- **R-O5-4（darwin 条目）**：MLX/Metal 条目为合成占位结构表达（B5-14 同族），实装归 M1 窗口；脱敏红线（合成名）。
- **R-O5-5（主题持久化）**：localStorage `theme` + `document.documentElement.dataset.theme`；默认暖炭黑（设计稿原文）；绝无全局侧栏平台切换按钮（宿主感知自动）。
- **R-O5-6（双表严禁混同）**：by_pool（用户视角，池聚合含兜底）与 by_model（物理模型视角）两张独立统计表，禁止合并视图。

## 任务分解（TDD）

- [x] S1 缺口1 catalog darwin 原生条目（RED：条目校验/平台门禁扩展）——458d603
- [x] S2 缺口2 deploy_wizard 宿主感知（RED：双平台参数化）——7166e2d
- [x] S3 缺口3 metrics 分窗+by_pool/by_model（RED：窗口/聚合/双表独立）——4a202e3
- [x] S4 缺口4 engines params 透传（RED：校验/透传/兼容三件）——5446a3d
- [x] S5 视觉系统贯通（RED：主题切换/持久化/机械门 7 断言）——fbaa105
- [x] S6 骨架+路由重定向（RED：六区/深链/7 条重定向 10 断言）——2acd725
- [x] S7 六工作台（每台一 commit）：①d937c65（+覆盖补全 c11b149）②fc747f2 ③8f064fa ④92a18da ⑤e752e27 ⑥2d2c8d7；插单收口：S3f ed76ebb、并办 7e4f0ee、S7g 23738de、S7h 032e791、S7i 14844af、S7j 447881f
- [x] S8 验收+版本 0.1.22（vitest/tsc/eslint/cssIntegrity + e2e 双端 + Mac Playwright 接力）——版本位三镜像 bump 0.1.21→0.1.22（packages/product/package.json、gateway/pyproject.toml、atlasfabric_gateway/__init__.py；test_version_mirror 钉同值；lock packages/product 记录随版本位对齐 0.1.22）+ 双 CHANGELOG（根 [0.1.30]/product [0.1.22]，按先例 bump 不标（正式发布））；console vitest 697 绿（78 文件，含 cssIntegrity 机械门）+ tsc 0 错 + eslint 0 错（2 条既有 react-hooks warning 在案）；gateway pytest 1419 passed + 1 skipped + 45 subtests（8m39s）；product-e2e 全步 PASS（53 PASS 行；e2e 门禁追平 commit d7397d6：S3e-2 身份列凭据读 + 无凭据降级 pin + 目录集含 S1 合成条目 + 审计列读取移到清库 PUT 前）；Playwright 四视口×双主题归 Mac 接力（空表见「Playwright 四视口×双主题验收」节）

## 评审收编（Mac fabric-reviewer @81f4fa7 方案评审，2026-12-12；PR#104 评论 7630920123）

结论：**方案成立、分解无阻断**（六区/重定向/视觉/缺口/Rulings 与设计稿逐节核对全过）。收编：

- **P-O5-1（Important，S3）→ R-O5-7**：`day|month` 为**自然窗**非滚动窗（S3 实现已按边界而非 WINDOW_SECONDS 落，方向正确）；时区锚钉死=**网关本地时区**（本地午夜/月首 → epoch → UTC ISO cutoff 与存储同轴；用户「今日/本月」直觉优先，单机本地网关产品语义）；单测钉跨日/跨月边界；总览台「今日活跃模型分布」复用同锚（S7 注记）。
- **P-O5-3（Important-Minor，S3）→ R-O5-8**：by_pool 对存量 NULL pool_summary 行**排除 + 响应注明**（`by_pool_note` 字段说明口径）；不做 (direct) 组（避免直连/池路由混淆）；RED 钉差值可解释性。
- **P-O5-2（Minor，S2）**：darwin 屏蔽面精确化——仅屏蔽「仅 Linux CUDA 的容器框架」（vllm/sglang CUDA 形），不误伤 darwin 上非 CUDA docker 形态；S2 已落实现按此口径修正。
- **P-O5-4（Minor，S4/S7）**：argv 硬值与 params 双源并存时占位符替换不碰硬值；本地推理台对「argv 含对应硬值」给「需检查」标注（S7 实现细节）。
- **P-O5-7（Minor，S8）**：Playwright 四视口具体尺寸与 Mac 在 S8 验收清单落定时钉死。——**已钉死（2026-12-12 Mac 接力终验）：1440×900 / 1280×800（--main-max 设计宽）/ 768×1024（≤900 断点）/ 390×844（≤640 断点），全量 PASS，见文末验收表。**
- **S6c/第五批安全收口与延窗项**见处置节（no-store/脱敏同规则/共享观测授权策略；索引化重构延窗）。

## S7-⑦ 钥匙面事实链结论（2026-12-12，vince-pc 实核定稿）

- **console 现有凭据存取机制（0.1.7 安全域核实）**：keys 域 = 脱敏读
  （GET /admin/keys 只出 id/ref + 安全元数据，服务端剥 key/digest）+
  write-only 意图端点（/admin/security/* 签发一次性回显、按 id 吊销）；
  明文不进浏览器数据层、不从列表反取。console **不持久持有**任何凭据。
- **网关受限明细判定机制（S3c/S3e 实核）**：`_telemetry_detail_allowed`
  ——policy off 恒放行；非 off 按数据面同一钥匙库校验 `Authorization:
  Bearer` / `x-api-key`（enabled + expires_at 同规），无有效凭据 → 差异化
  降级（restricted_sections 标注，非 401）：/api/metrics（by_pool/by_model
  双表段）、/api/requests（pool_summary 轨迹 + 身份列）、/metrics（模型
  标签序列）、/api/anomalies（自由文本面，S7 同批纳入）、/api/metrics/
  providers（provider 身份聚合，S7 同批纳入）。
- **钥匙面实现（S7-⑦）**：telemetryKey.ts 模块级**内存会话**（不进
  localStorage/sessionStorage——明文不落浏览器持久层，续 0.1.7 纪律）；
  持钥匙时观测面 fetch（metrics/requests/anomalies）携带 Bearer 头；
  未持钥匙保持降级引导（restricted_sections 驱动 UI）；settings 签发一键
  填入试验台与观测会话（同源内存）。

## 进入实现的最小记录（migration-review.md §2）

`设计状态：草案 v1（设计稿=Mac 定稿；待 Mac 对本分解评审）｜裁决日期与范围：设计稿@2026-12-11 用户逐项确认；本块=O5 全量+三缺口+O6 不在本块｜保留项：旧 islands 暂留、CAS/生命周期语义、声明≠运行值契约、单包克制（无新 runtime 依赖）｜必验平台与隔离方式：双端单测+e2e+Mac Playwright 四视口双主题（接力 ping）｜回退动作：patch 位回退（路由兼容层）｜负责端：vince-pc 实施；Mac 设计稿作者+Playwright 终验`

## 安全评审处置（S1–S4 commit 后自动评审；本节只记处置，不记过程）

### 第四批（2026-12-12，vince-pc S3b 单 commit 收口）

| # | 发现 | 处置 | 落点 |
|---|---|---|---|
| 1 | by_pool 全历史窗：`window_pool_rows(None)` 写锁内物化 + 逐行 JSON 解析无上界 | **轻缓解**：行上限常量 `POOL_ROWS_MAX=20000`（超限按 rowid 取最近 N 行，LIMIT N+1 探测不误标）+ `by_pool_truncated` 诚实降级标志入 /api/metrics 响应；**独立读连接重构延后**（重审窗口 = O5 用量观测实测负载） | requestlog.window_pool_rows；handler |
| 2 | /api/metrics 鉴权面核实：现状全模式未门控（0.1.x 安全模型=回环绑定即边界，`__main__` 拒非回环绑定"admin API 未鉴权"；policy 只门数据面；console 同源 fetch 不带凭据） | **新增双表段凭据门**：by_pool/by_model 段 policy 非 off 时按数据面同一钥匙库校验（Bearer/x-api-key、enabled、expires_at 同规），无有效凭据 → 段降级不返回（`restricted_sections` 标注，非 401，既有 totals/by_status 面零破坏）；off 模式恒放行。**遗留候选**：全 admin/观测面 Host 头加固——随前端接钥匙面（S7 用量观测）另行裁决 | server._metrics_sections_allowed |
| 3 | 选择失败（池命中但无就绪目标）只记请求行、无 pool_summary → by_pool 可用性虚高 | **入账**：sel.error 分支写最小 v1 摘要（零 attempts/retries/fallbacks + outcome=pool_unavailable，first/final 明确 null）——计入可用性、不计上游活动；C1 固定码纪律不变（sel.error 细节仍走异常账） | server._handle_pool_inference |
| 4 | 存储 ts（now_iso=+00:00 形）与窗口 cutoff（Z 形）同秒字典序错位——恰在边界秒的行被排除（day/month 边界窗放大既有瑕疵） | **同轴归一**：SQL cutoff 统一经 `_sql_cutoff` 归一为 +00:00 形再比较（四个查询面 window_rows/window_stats/window_pool_rows/window_provider_stats 同批收敛）；展示时间戳（from_ts 响应字段）保持 Z 形——展示与 SQL cutoff 分离 | requestlog._sql_cutoff |

### 第五批（2026-12-12，vince-pc S3c 单 commit 收口）

| # | 发现 | 处置 | 落点 |
|---|---|---|---|
| 1 | 共享观测授权策略：/api 读面 0.1.x 本就不门控（事实链核实：回环绑定即边界；`_guard_local` Origin/Host 守卫仅覆盖写面；console 同源 fetch 无凭据且常规路径渲染 /api/requests 的 model/upstream 列） | **路由清单 + 共享策略** `_telemetry_detail_allowed`（S3b-4 门共享化）：/api/metrics（by_pool/by_model 双表段）、/api/requests（**仅剔除原始 pool_summary** 逐跳轨迹——身份列为 console 无凭据渲染的既有消费面，保留不锁死）、/metrics scrape（模型标签序列剔除，核心无标签序列保留 + 固定注释说明）。policy off 全放行；非 off 无凭据 → 兼容面保留 + `restricted_sections` 标注。/api/anomalies 与 /api/metrics/providers 列为**候选**（异常文案为自由文本需单独评审；随 S7 钥匙面同批） | server._telemetry_detail_allowed；_handle_requests_list；/metrics |
| 2 | pool_summary 落库模型名字段绕过已知密文集（顶层 model 列走 _acct_safe_model，JSON blob 不走——客户端可控 requested_model 可携带非 sk- 形已知密钥原样落库） | **同规则收口**：_record 单一 choke point 增 `_scrub_pool_summary_models`——requested_model + first/final_target 的 requested_model_id/actual_model_id 同走 _acct_safe_model；选择失败（sel_summary）与正常尝试（build_pool_summary）同规 | server._scrub_pool_summary_models |
| 3 | 凭据判定的差异化响应可被缓存旁路（/api/metrics privileged 与 restricted 两态无 Cache-Control） | **no-store**：/api/metrics 两态同加 `Cache-Control: no-store`；/api/requests 自本批起同为差异化响应，两态同加（同据由） | server /api/metrics、_handle_requests_list |
| 4 | 索引化/独立读连接/查询 deadline 重构（读面成本界） | **延窗记账**：与第四批 #1 同窗（O5 用量观测实测负载后裁决）；POOL_ROWS_MAX+truncated 已缓解 | ledger 本行 |

### 第六批（Mac O5 方案评审收编，2026-12-12，vince-pc S3d 单 commit）

| # | 评审项 | 处置 | 落点 |
|---|---|---|---|
| P-O5-1 | day/month 自然窗时区锚二选一 | **裁决=本地锚（R-O5-7）**：_boundary_epoch 改 localtime/mktime（本地午夜/月首 → epoch → UTC ISO cutoff 与存储同轴，_sql_cutoff 归一比较）；DST tm_isdst=-1 交本机规则；推翻 S3 初版 UTC 锚并如实改注；测试 TZ 注入钉死（UTC 退化形 + Asia/Shanghai 本地 00:30 归当日 + 本地跨月首） | observability._boundary_epoch |
| P-O5-3 | by_pool 存量 NULL pool_summary 行口径 | **R-O5-8**：NULL 行排除（window_pool_rows 既有 WHERE 门，聚合测试已钉）+ 响应增 `by_pool_note` 固定说明字段；不做 (direct) 组（避免直连/池路由混淆） | observability.BY_POOL_NOTE；handler |
| P-O5-2 | darwin 屏蔽面精确化 | **修正**：屏蔽面收窄为「仅 Linux CUDA 的容器框架」——vllm/sglang（CUDA 形）屏蔽，docker 形态不限 CUDA 不误伤（recommended[ docker]=True）；platform_note 文案随口径收窄；S2 断言调整 | deploy_wizard.deploy_options darwin 分支 |

### 第七批（2026-12-12，vince-pc S3e 单 commit 收口）

| # | 发现 | 处置 | 落点 |
|---|---|---|---|
| 1 | Prometheus /metrics 抓取面无 Cache-Control（两态差异化响应可被缓存旁路） | **no-store**：/metrics 两态同加（认证形态 Bearer/x-api-key 经共享策略判定，RED 含 x-api-key 形） | server /metrics |
| 2 | /api/requests 受限面仅剥 pool_summary，身份列（model/upstream/provider/key_name）仍无凭据透出 | **显式白名单**（收窄 S3c-3 初版）：受限行只留行骨架计数（ts/route/status/耗时/字节/TTFT/tokens；error 为 C1 固定码面），身份字段一律留在 detail 门内（`_REQUESTS_ROW_SAFE_FIELDS`）；restricted_sections 标注改 requests.detail。console 无凭据明细为降级态——接钥匙面=S7 事项（与前批记账一致） | server._handle_requests_list |
| 3 | recent(limit) 读路径遗留 caller-supplied 字段（事实核实：recent 为固定列清单，自由面=pool_summary JSON blob——record 写入透传 json.dumps、读回 verbatim，writer 漂移/手改 DB 的遗留键经 /api/requests 外泄） | **读取沿 v1 形白名单**：_pool_summary_read_shape 三层（顶层/目标身份/逐 attempt）剥遗留键；**落盘迁移（v7 或原地清洗）延窗**——涉存量数据迁移面，收官审计裁决 | requestlog._pool_summary_read_shape |
| 4 | 路径选池请求 requested_model 持久化 | **裁定不改码**：O1 D5 既定语义（保留原请求模型名经脱敏展示，S3c-2 已对齐密文集脱敏）；再收窄损客户端误配诊断价值。重审窗口=收官审计 | ledger 本行 |

### 第八批（2026-12-12，vince-pc S3f + 并办小项单 commit 收口）

| # | 发现 | 处置 | 落点 |
|---|---|---|---|
| 1 | recent() 损坏摘要 `except ValueError: pass` 原样透出——存储原文（含潜在遗留键）经 /api/requests 外泄 | **S3f 类型化投影 fail-closed**：JSON 解析失败/顶层非 dict/v != 1 → 摘要位置置 null（不透传原始存储值）；v1 白名单投影保持；嵌套 attempts 非 dict 条目置 null（不透传原始标量）；诊断面=网关日志一条固定无内容计数（不携带原文）。RED：损坏行→null 非原文（含 HTTP 读面） | requestlog._pool_summary_read_shape + recent |
| 2 | requested_model 历史暴露（「未验证历史行」） | **裁定不改码，归并收官审计延窗**：pool_summary 列 0.1.17（v5）起才有值，晚于记账脱敏落地（0.1.15-16）——历史暴露面实际不存在；与第七批 #3 落盘迁移同窗（收官审计统一裁决 requested_model 语义与存量迁移） | ledger 本行 |

### 第九批（2026-12-12，vince-pc S7g 单 commit 收口——console connectSnippets）

| # | 发现 | 处置 | 落点 |
|---|---|---|---|
| 1 | 接入片段插值（model/pool/URL）未按目标上下文序列化——双引号 shell 插值形态允许展开/命令替换（`$(…)`/反引号注入样例可穿越到用户粘贴执行的 shell 行） | **S7g-1 序列化按目标格式**：POSIX shell 单引号包裹（内部单引号 `'\'''` 转义，禁双引号插值形态）、TOML 基本字符串转义（\\ \" 控制符 \uXXXX）、Python repr 形态字面量；三格式各一个**往返 RED**（值含引号/反斜杠/换行/`;$(...)` 元字符 → 粘贴目标解析回原字面量、无逃逸）；凭据恒 `<your-gateway-key>` 占位不变 | console connectSnippets.ts（shQuote/tomlBasicString/pythonLiteral） |
| 2 | `/pool/<segment>/v1` 段直接用池键原样拼接——fabric- 前缀两端重复（客户端带前缀 + 服务端 `forced_pool=f"fabric-{segment}"` 再补一层 → 池不可达） | **S7g-2 池段规范映射**：segment = 池键剥**恰好一层** `fabric-`（无前缀原样）再 encodeURIComponent；网关侧契约实核钉住（`_POOL_ENTRY_RE = ^/pool/([^/]+)/v1/(…)$` 段为 raw 路径段**无解码**，服务端补回一层前缀——两端「剥一层↔补一层」严格对齐）；RED：fabric-foo→/pool/foo/v1、foo→/pool/foo/v1、fabric-fabric-foo→/pool/fabric-foo/v1（剥一层）；需百分号编码的键在路径入口不可寻址（与 fabric-* 命名空间一致，测试注释如实钉住） | console connectSnippets.poolUrlSegment |

### 第十批（2026-12-12，vince-pc S7h 单 commit 收口——console LocalWorkbench）

| # | 发现 | 处置 | 落点 |
|---|---|---|---|
| 1 | 重启生命周期 fail-open：`stopped.ok \|\| true` 恒真——停止失败（foreign_port 409 等）仍强制 start | **S7h-1**：仅 stop 确认成功（200 含 already_stopped 语义）后 start；失败/不确定 → 保留「需重启」警示 + 浮出失败信息（重启中止横幅）；start 成功（运行态确认新配置接管）才清徽标。RED：stub stop 409 → 不发 start + 警示保留 | console LocalWorkbench.restart |
| 2 | 草稿 CAS 失纪律：保存用**保存时**视图 revision——后台被他端推进后提交会静默覆盖 | **S7h-2**：草稿创建时捕获 engineId + revision，提交体恒用草稿创建时 expected_revision；409 → 保留未保存编辑 + 冲突提示（核对合并重试），绝不静默覆盖。RED：两轮 GET 间 revision 4→9 → 提交体 expected_revision=4 且 409 后输入值保留 | console LocalWorkbench draft/save |
| 3 | argv/env 编辑 join("\n")/split+trim 往返破坏含换行/首尾空白/引号的参数元素 | **S7h-3**：高级区改 JSON 形态（argv 字符串数组 + env 对象的结构化真值文本框），保存时 parse 校验——非法 JSON 阻断保存并标注；RED：含换行+首尾空白+引号元素往返无损、`[not json` 阻断不发 PUT | console LocalWorkbench 高级折叠 |
| 4 | 引擎 ID 动作 URL 段拼接未规范化 | **S7h-4（核后钉住）**：engineAction 已严格一次 encodeURIComponent（`/` → %2F、字面 `%` → %25，RED 双形态断言）；网关侧契约实核：`_handle_engine_action` 对 `urlsplit(self.path).path` 做 `path.split("/")` raw 段逐字匹配**无解码**（与 pool 入口同契约）——保留字符 id 在动作路由不可寻址，与引擎命名空间一致，测试注释钉住 | console api/af/engines.engineAction |

### 第十一批（2026-12-12，vince-pc S7i 单 commit 收口——console CloudWorkbench）

| # | 发现 | 处置 | 落点 |
|---|---|---|---|
| 1 | 凭据轮转虚报：key 替换无意图标注、外部托管 key 报错被吞、失败也显示成功 | **S7i-1**：非空替换键 payload 带 `key_action:"replace"`；网关对外部托管 key 的报错（external_key_managed 等 probe 族）如实浮出且**不清输入**；仅服务端确认成功后显示「已保存」并清空。RED：stub 回托管错误 → 错误显示+输入保留；成功回执 → 才清；无 key 编辑 → 不带 key_action | console CloudWorkbench.update |
| 2 | 跨预设凭据串用：单一共享 presetKey 被所有预设 Add 按钮共用——A 的凭据可被串提交到 B | **S7i-2**：per-preset 键控凭据输入态（切目标天然隔离）；在途防并发重复提交；成功添加清空对应输入。RED：A 输入 key → B 输入为空；A 提交后 A 清空 | console AddSourceDrawer |
| 3 | 草稿 CAS 失纪律：提交用渲染时指纹且全字段覆盖——他端推进后被静默覆盖 | **S7i-3**：对齐 S7h-2——挂载即捕获 config_fingerprint；提交体只带**显式编辑过的字段**（enabled/URL/key 各自 dirty 追踪）；409 → 保留编辑 + 提示重载合并；enable 开关失败回滚服务端确认态。RED：两轮间 fingerprint fp-1→fp-9 → 提交体带 fp-1 且仅 dirty 字段；409 后开关回滚 | console ProviderDetail |
| 4 | 探测结果过期：连通性结果不绑定探测时配置版本——改配置后旧「通过」沿用 | **S7i-4**：doProbe 结果绑定探测时 fingerprint，渲染前与当前版本比对——不匹配即丢弃不显示；凭据变更（保存成功推进指纹）后既有结果自动失效。RED：探测后配置推进 → 旧结果不显示 | console ProviderDetail.doProbe |
| 5 | spec 模型开关无效面 | **S7i-5（核出语义，如实钉住）**：cloud.py `floor_models = enabled_models ∪ model_specs 键`——声明面模型（model_specs 键）**恒可路由**，disable 对其无实效 → 渲染为「可路由（声明面）」锁定徽标、不给无效勾选控件；仅 user-added（非 spec）模型提供有效 enable/disable 勾选。RED：声明面三模型锁定无 checkbox；user-added 勾掉发 disable | console ProviderDetail 模型网格 |

### 第十二批（2026-12-12，vince-pc S7j 单 commit 收口——console CloudWorkbench 终态批）

| # | 发现 | 处置 | 落点 |
|---|---|---|---|
| 1 | 失效端点不区分「显式清除」与「未触碰」——清空 base 被当未编辑，旧端点残留生效 | **S7j-1**：显式清除（置空）→ 提交体带显式 `null`（未触碰字段仍缺省）；网关侧契约钉住（provider-update 收 null 即摘除端点，最终端点集在探测/使用前重算——被移除端点零请求零凭据替换）。RED：清 anthropic_base 保存 → payload `anthropic_base: null` + openai_base 缺省 | console ProviderDetail save |
| 2 | 凭据轮转代际：无独立 generation 面——并发轮转后重试恒 409 或被静默覆盖 | **S7j-2（核后择一：以 fp 代代际）**：核清网关无凭据 generation 字段，轮转即配置写 → config_fingerprint 变更，fp 已覆盖代际（ledger 注明「以 fp 代代际」）；冲突 → 编辑保留 + **显式重锚**刷新后的新代际（await 重取后读缓存），重试以新 fp 成功；拒绝/失败更新旧凭据在服务端维持生效（网关语义）。RED：fp-1→fp-9 并发轮转 409 → 重试 body fp-9 → 200，编辑跨 409 保留 | console ProviderDetail.update |
| 3 | 探测结果代际回传 | **S7j-3**：结果绑定探测时 fp（前端绑定形态——网关无代际回传字段，核后择一），渲染前与当前确认 fp 比对，不匹配即丢弃；轮转成功（fp 推进）即失效既有结果。RED：探测 → 轮转成功 → 旧结果不显示 | console ProviderDetail.doProbe |
| 4 | enable 开关 pinned 到草稿期 fp——立即动作被陈旧基版本阻塞，且可能与未保存编辑混提交 | **S7j-4**：enable 开关脱离 pinned draft——走最新确认态 fp（独立 CAS 路径），提交体只含 enabled 不夹带草稿编辑；pending 禁用防并发；成功/冲突后对账显示，未保存端点/凭据编辑保留不静默 rebase。RED：草稿 URL 编辑在场切开关 → 提交体 fp-9（最新确认）+ 仅 enabled + URL 编辑保留 | console ProviderDetail 开关 |

**终态声明（第十二批）**：CloudWorkbench.tsx 自本批起进入终态——后续安全评审对同面（凭据/指纹/开关/模型网格）发现只 ledger 记账不派修，收官审计统一复核。

### 第十三批（2026-12-12，安全评审 CloudWorkbench 同面再报——按终态令全部只记账不派修）

| # | 发现 | 处置 | 落点 |
|---|---|---|---|
| 1 | provider 安全态 lost update（HIGH）：enabled 双写口（草稿保存路径与立即开关路径）与 reanchor/freshFp 交织——并发窗口下 enabled 态可能被另一路径以重锚后 fp 覆盖 | **记账（终态令）**：终审可见项——两写口的 CAS 基收敛语义需收官审计统一复核 | console ProviderDetail（enabled 双写口） |
| 2 | 凭据轮转不覆盖 fp（MEDIUM）：fp 只反映配置形状，不含凭据秘密本身——轮转同形不同密不推进代际 | **记账 + 跨层设计项**：需网关暴露 opaque credential generation 并与配置版本原子提交——**跨层设计项（网关新字段），非 UI 可修** | console + gateway（新字段设计） |
| 3 | 移除端点被网关凭据确认门拒绝（MEDIUM）：S7j-1 显式 null 与网关探测门冲突——removal-only 更新在外部托管 key 下被 probe 门拒绝，无法持久化 | **记账 + 已知功能限制**：外部托管 key 的移除路径暂不可持久化——UI 已诚实提交（显式 null）但网关拒绝；**Mac 终审必须知悉此项**（终审请求点名） | console S7j-1 ↔ server provider-update 探测门 |

## 已知限制与设计适配（S8 收口汇总——每项现状/影响/重审窗口一行）

- **1. CloudWorkbench 第十三批安全评审三项（终态令：只记账不派修）**——现状：①enabled 双写口（草稿保存路径 × 立即开关路径）CAS 基未收敛，并发窗口下 enabled 态可能被重锚后 fp 覆盖（HIGH）；②凭据轮转不推进 fp——无 opaque credential generation 面（跨层设计项，需网关新字段与配置版本原子提交，非 UI 可修）；③外部托管 key 下移除端点（显式 null）被网关探测门拒绝、不可持久化【**终审必点名**】。影响：①并发下 enabled 态覆盖风险；②轮换同形不同密后代际不可见（UI 回执如实但无代际区分）；③外部托管 key 用户无法经 UI 摘除端点（UI 已诚实提交，网关拒绝）。重审窗口：三项统一归收官审计统一复核（②需网关字段设计裁决；③需网关探测门对 removal-only 放行或替代摘除路径裁决）。
- **2. 近 7 天趋势 = 四窗柱状条口径**——现状：总览台「近 7 天调用趋势」卡实为四窗（近1h/近24H/今日/近7天）累计请求柱状对比，非逐日时间序列（StatusWorkbench TREND_WINDOWS）。影响：趋势粒度为窗累计对比，读不出逐日起伏。重审窗口：O5 用量观测实测负载后随 metrics 读面演进裁决是否升级逐日序列（与第四批 #1 独立读连接延窗同族）。
- **3. 三协议 dry-run 第三协议复用 openai 形**——现状：池控编排抽屉 dry-run 实发 openai/anthropic 两形；responses 不另发——复用 openai 形结果并标注「同 openai 形选择（openai 形桥语义）」（/v1/responses 无状态经 openai 形桥，池选择同一）。影响：responses 形 dry-run 非独立实发，等价性依赖桥语义「同选择」。重审窗口：桥语义或池选择分协议差异化时重审（PoolsWorkbench dryRun 面改动时连带）。
- **4. 模型网格 spec-backed 不可 disable 语义锁定**——现状：cloud.py `floor_models = enabled ∪ model_specs 键`——声明面模型恒可路由；UI 锁定呈现「可路由（声明面）」不给无效勾选（S7i-5，仅 user-added 勾选有效）。影响：声明面模型无法经 UI 停用（需删 spec 或 provider 级 disable）。重审窗口：网关 floor 语义变更（声明面可 disable）时随契约重审。

## Playwright 四视口×双主题验收（Mac 接力——P-O5-7 已钉死；本表由 Mac 终验填写 2026-12-12）

**结论：四视口 × 暖炭黑/暖瓷白全量 PASS（162 断言，161 直过；1 条 = favicon 404，资产缺口 nit 非缺陷，见备注）。** 设计门禁逐项：无溢出（六台 × 8 组合水平溢出均为 0）、对比度达标（AA 实测：暖炭黑 body 14.93 / 卡片次级 5.99；暖瓷白 body 15.25 / 卡片 6.04）、Esc 关闭抽屉（4/4 视口）、剪贴板复制（4/4 视口）、旧 Hash 重定向 7 条全过、主题切换经侧栏真实控件 + 重载持久化、usage 无钥匙降级 ↔ 钥匙解锁双态（by_pool/by_model 双表渲染）、三协议试验台 chat 实发、密钥明文零泄漏（48 次 leakscan 全 clean）、控制台零 JS 错误。
视口钉死依据：1280×800 = `--main-max` 设计宽度；768×1024 覆盖 workbenches.css ≤900 断点；390×844 覆盖 shell.css ≤640 断点与移动端折叠导航；1440×900 为桌面宽基线。
执行环境：**双端验收候选 tgz（sha256 568f0047…957，见制品验收）隔离安装**的网关伺服单文件控制台（127.0.0.1:9733），种子 = 多路 12 请求（openai/messages/responses/池双入口/引擎/404/401）；驱动 = playwright-core 1.66 + Chromium 1255（Mac）。证据 56 图：Mac 作业目录 `~/.local/state/atlasfabric/jobs/pr104-5fefb9bc-final-review/live/evidence/`。

| 视口（钉死） | 暖炭黑 | 暖瓷白 | 证据/备注 |
|---|---|---|---|
| 1440×900（桌面宽基线） | PASS | PASS | 36 断言；无溢出 + 泄漏扫描 clean + Esc/剪贴板过 |
| 1280×800（--main-max 设计宽） | PASS | PASS | 54 断言（含 7 条重定向、钥匙解锁双态、对比度 AA、试验台实发）；favicon 404 → nit 记账（index.html 无 icon link，浏览器自动请求落 404，非 JS/渲染缺陷） |
| 768×1024（≤900 断点） | PASS | PASS | 36 断言 |
| 390×844（≤640 断点，移动） | PASS | PASS | 36 断言；侧栏折叠为顶栏导航，主题切换经 UI 控件 |


## 发版收口（2026-12-12，vince-pc 发版主责端）

- **合入**：PR #104 merge → main `67a9d1f`（CI 四检查全绿 @5fefb9b：af-mainline / impl-line-gate / product-e2e 1m13s / test-build 10m48s；Mac e629208 Playwright 回填随分支并入）。
- **tag/Release**：`v0.1.22`（annotated）落在已验收构建提交 `5fefb9b`；Release 资产 = 验收原件 tgz + sidecar .sha256（568f0047…fa957，60,171,503 B）。创建过程遇网络慢窗：draft 中断一次删除重建（gh 孤儿 draft 三个待清）。
- **publish**：run 48914525612——发布本体成功（`+ @atlaswork/atlasfabric@0.1.22`、provenance sigstore logIndex=4358368473）；复核步第三连例传播超窗判红，「勿直接重发（409）」纪律执行。**三连例固化：publish.yml 复核步窗加长/退出码专门化 = 门禁基建专项首位候选。**
- **三验（发版端 vince-pc 独自完成）**：①integrity 逐字符 MATCH；②attestations SLSA v1；③`dist-tags.latest=0.1.22`；④registry tarball 下载对账 = 验收原件**逐字节同**（568f0047…）。四项全过，0.1.22 发布完整闭环。
- **已知限制四项随收官审计复核**（Mac 终审意见）：①enabled 双写口收敛方向（0.1.23+ 裁决队列）；②凭据 generation 网关字段；③外部托管 key 移除路径放行裁决；④近 7 天趋势口径随读面演进。Minor：console `__APP_VERSION__` 未随产品位 bump（footer 显示滞后），纳入收官审计 bump 清单。

# P0-3（G3）server.py 按域拆分——实施计划 v1.2

> 状态：**v1.2（双批准收口：Mac 终审 v1.1 ✅ + altasfabric-review 整体层 #154 通过 ✅，
> PS-1/2/3 行动项吸收）——TDD 开工**。
> 依据：已批排期 P0-3=G3 行；用户 D1 裁决（2026-12-15，经 altasfabric-review 转达）：
> 拆分基建 PR 占一个 patch 位（0.1.37），双线实现自 0.1.38 起步。
> 基线 main 8ded822（#152 已入）；分支 feat/p03-server-domain-split。
> **时序**：#152 已合（8ded822）——时序约束已解除，T1 即刻开工。

## 0. 迁前审视（对 migration-baseline 清单）

本块为**内部结构性重构**（非 InferFabric 迁移吸收）：无新面吸收，无双端兼容面变化，
外部行为零变化是验收本身。迁移基线清单中适用于本次的仅有：**既有缺陷单列不借机改
语义**（A2/A5 现状缺陷在拆分中逐字保留，修复归属线 A 分批）；**fixture 脱敏**（parity
请求矩阵用 stub 假名）。其余项不适用（无行为变更、无版本位、无发布动作——版本位
bump=合入前最后一次 rebase 后按 R5，归属发布链不属本块代码提交）。

## 1. 结构事实（survey 实测，main 7d541eb 前身 1cd6983 树）

- server.py 6152 行、48 顶层符号；**仅 3 个真入口**（GatewayServer :801、Handler
  :1070 内嵌、make_server :867-5566）；**全部业务 handler 是 Handler 方法**（闭包
  捕获 make_server 局部状态）——抽取形态=mixin + 显式 ctx，非裸函数搬移。
- 最大连续块：**A=cloud 3841-4530**（~690 行，_cloud_body→_handle_cloud_provider_alias，
  两端干净）；**B=pools 2755-3693**（~940 行，内嵌 2679-2754 shared 需先抽出）；
  C=pools 2502-2604（~103 行）；D=模块级 646-767（cloud/数据面混居）；E=pools 常量
  769-799+5694-5720。
- **无函数级互调回环**。依赖单向性：pools→cloud（`_pool_forward_once`→
  `self._cloud_credential` :3156、apply_upstream_auth :3297）；entry→cloud 最密
  （`_handle_inference` :4531-5318 消费 6+ cloud 符号）；cloud→pools 零。
- make_server 局部可变状态（拆分必升格）：`_cloud_candidates` :906、
  `_cloud_last_discovery` :907（cloud 域读 :3865/写 :4133/:4144）、`_oauth_ledger`
  :911（cloud 读+**数据面写** :5091）、`_quota_store` :914（同上双域）；模块级
  `_ADMIN_WRITE_LOCK` :44（三域共读，**必须留 server.py**）、`_POOL_COOLDOWNS`
  :5694（pools 专有，随 pools 走）。
- 分发层内联交叉（拆分后经 import 引用，不构成回环）：do_GET /admin/pools/catalog
  内联 `cloud_mod.read_cloud` :1345；do_POST /admin/cloud/reload 内联 `_cloud_view`
  :1581；`_merged_model_view` :2755 合并 cloud 模型+_POOL_COOLDOWNS :2816。

## 2. 拆分设计（纯机械搬移，行为零变化）

### 2.1 模块与内容

| 新模块 | 内容（搬移） | 域归属（门禁清单收编见 §5） |
|---|---|---|
| `cloud_handlers.py` | A 块 3841-4530 全部（cloud/OAuth handler）+ `_CloudHttpError` :844 + `_cloud_provider_model` :747 + `_split_source_address` :722 + `_resolve_direct_target` :2605（唯一调用方 `_handle_inference`，归 cloud 被 entry 调）+ **`_cloud_probe_model` :61（Mac 终审②：仅 A 块消费 provider-test/provider-update，D5 修复将动它，归属锚死 cloud_handlers）** | cloud（线 A） |
| `pools_http.py` | C 块 2502-2604 + B 块 2755-3693（先抽 2679-2754 `_guard_api_key`/`_telemetry_detail_allowed` 留 server.py shared）+ E 块（`_POOL_*` 常量 :769-785、`_pool_no_eligible_message` :792、`_affected_pools_for_models` :5697、`_POOL_COOLDOWNS` :5694） | routing（线 B） |
| 留守 server.py | 入口三件（GatewayServer/Handler/make_server）+分发主链+plumbing（`_json/_err_json/_pool_error_json/_read_body/_record/_emit/_guard_local`）+**`_handle_inference`** :4531-5318（数据面双域核心，留守=churn 最小）+Responses 协议族 :126-644+校验族 :5582-6152+`_ADMIN_WRITE_LOCK` | 共享/entry |

**#152 触点→文件表（Mac 终审①，交接面）**：

| #152 触点 | 拆分后落点 | 线 A 后续修复写哪 |
|---|---|---|
| discover 列模型 URL 归一（:4121，A 块内） | `cloud_handlers.py` | 线 A 域内直写 |
| D2a/D2b 直路云分支转发 URL 归一（:4866/:4907，`_handle_inference` 内） | 留守 `server.py` | 共享协调面（rebase-only，先合方写） |
| `_openai_chat_path`（D 块，#152 新增） | 随 D 块处置：被池+直连共用=shared，留 server.py | 共享（同 `_anthropic_messages_path` 现状） |

### 2.2 状态升格与注入（唯一非纯搬移点，逐字同由 parity 钉）

- make_server 局部 `_cloud_candidates`/`_cloud_last_discovery` 升格为
  `CloudRuntimeState` 命名空间（进程内语义不变：重启即失、无持久化）；经
  `self._cloud_rt` 供 cloud_handlers 方法访问。
- `_oauth_ledger`/`_quota_store`/engine mgr/state stores/log/`_ADMIN_WRITE_LOCK`：
  以 `self._deps`（ServerDeps 只读命名空间）注入两 mixin；**引用处仅改
  `裸名 → self._deps.X`，不改任何取值/时序/锁粒度**。
- pools→cloud 调用（:3156 `_cloud_credential`、:3297 `apply_upstream_auth`）改为
  模块 import；apply_upstream_auth 三调用点（3297/3916/4983）语义面不动。
- mixins：`class CloudHandlersMixin` / `class PoolsHandlersMixin`；Handler 改多继承
  `Handler(CloudHandlersMixin, PoolsHandlersMixin)`；方法体**逐字保留**（除 §2.2
  裸名注入改写与 import 行）。
- **跨域调用形态（PS-3 钉死，防两解）**：`_cloud_credential`（现 Handler 方法
  :3897）→ **CloudHandlersMixin 方法**；pools 调用点 `self._cloud_credential`（:3156）
  **原样零改写**——两 mixin 共享 self，调用形与现状逐字同。`apply_upstream_auth`
  三调用点经既有 `cloud_mod` 模块引用照旧。**import 方向不变量**：禁止
  `pools_http` 顶层 import `cloud_handlers`，反向亦禁；跨域调用一律经 `self.`
  （mixin 面）或既有 `cloud_mod`——违者=共享协调点，须评审。

### 2.3 禁改清单（拆分中逐字保留的现状，含已知缺陷）

- A2 池 /v1/v1 双前缀路径现状、A5 凭据 CAS 前置现状、A4 属性写现状——**不修不绕**；
- `_handle_inference` 数据面全逻辑（含 cloud 重试/退避/429 联动）留守原状；
- 错误信封字面（4064…4506 各 `_CloudHttpError` raise 与 `_err_json` 形）逐字；
- 所有注释中的锚点行号**不加不减不刷新**（行号漂移不构成契约变更——P0-1 契约 §约定）。

## 3. 验收（G3 行）——parity harness

**判据：同一合成请求抽取前后状态码/响应体/上游请求/副作用逐字同；动态字段单列差异
（掩码清单明列）；缺陷单列不改语义。**

- harness：`scripts/acceptance/p03-split-parity.sh`（+ 复用 `stub-upstream.py`）：
  1. 同一 fixture root 双实例：基线=拆分前 main 构建 tgz，对照=本分支构建 tgz
     （build-product.mjs，双端口 9191/9193）；固定 `ATLASFABRIC_*` 环境、同 stub 端口；
  2. 请求矩阵（每格记 status/body/upstream-requests/side-effects）：
     admin 面 providers CRUD×5（add/update/alias/models/delete）、discover×2（有/无
     discovery_enabled）、provider-test、**provider-update 409 config_conflict（Mac
     终审 parity 建议显式入矩阵：A5 现状路径拆分前后逐字同=禁改清单执行证据）**、
     oauth login-status、pools CRUD+validate+dry-run+servable+real-test、/v1/models、
     数据面 chat×3（池/直路云/404 no_route）、**SSE 流式×2（池+直路云各一——Q03
     契约②逐字节透传为拆分敏感路径，PS-2①）**、**直路引擎分支 chat×1（tier1 覆盖
     闭合，_stub_engine 现成，PS-2②）**、anthropic 入站×2（直通/桥）、错误信封
     ×4（400 invalid_config/401/404/**409 config_conflict=A5 显式用例号 P03-PAR-409**）；
  3. 比对：status+body 逐字节（掩码清单=请求 id 族 `msg_*`/`chatcmpl_*`/`resp_*`、
     时间戳、latency ms、pid、**`discovered_at`（PS-2）**——**报告单列**，掩码外
     零差异）；上游收到的请求（stub 记录逐条 JSON diff，headers 掩码 authorization
     后比对）；副作用=cloud.json/pools.json/bindings.json/**secrets/ 目录（provider
     add/update 写凭据槽=A5 现状路径副作用面，PS-2③）**/StateStore 快照 canonical diff；
  4. 基线自证：harness 先对**同树双跑**（拆分前 main vs main）全同——证明 harness
     本身零抖动，再跑拆分对照（TDD：harness 先红=对照未跑或抖动）。
- 单测全量 + product-e2e 全绿（门禁口径）；e2e c0/d2/z 套件在本分支重跑。

## 4. 任务分解（TDD）

| # | 任务 | RED→GREEN |
|---|---|---|
| T1 | parity harness 落地+基线自证（同树双跑全同） | harness 对注入差异探针（临时改一字节）必须红——证明比对有效后还原 |
| T2 | shared 先抽（`_guard_api_key`/`_telemetry` 留 server.py；`_pool_error_json` 判 shared-pools 留守）+ `CloudRuntimeState`/`ServerDeps` 注入骨架+**AST 静态完备性检查（PS-1）：提取 make_server 闭包全部自由变量集（`co_freevars`/AST Name 分析），对照注入改写清单逐一销账，未销账项=红——「漏改=NameError」升级为机械性证明（覆盖 parity 盲区：未覆盖路径漏改、与目标模块同名自由变量静默解析两类洞）** | 销账清单全绿+单测全绿（无行为变化提交） |
| T3 | cloud_handlers.py 抽取（A 块+D cloud 半+_CloudHttpError+_resolve_direct_target+_cloud_probe_model） | parity 矩阵全同+AST 销账全绿+全量单测绿 |
| T4 | pools_http.py 抽取（C+B-E） | parity 矩阵全同+AST 销账全绿+全量单测绿+product-e2e 绿 |
| T5 | 符号对照表定稿（survey §1 表随 PR 入 docs/sdd/2026-12-15-p03-server-split/symbols.md，**含 #152 触点→文件表（Mac 终审①）+块边界以符号切块行号仅备注（终审③，实测漂移 ±11）**）+P0-1 契约锚点同步（`_resolve_direct_target` 等锚点 @ server.py→@ cloud_handlers.py，搭本 PR，Mac 轻量签认——终审④）+协同文档写者指派 | — |
| T6 | 门禁清单收编（独立小 gate PR：cloud_handlers.py→cloud 域、pools_http.py→routing 域；§7+脚本同 PR） | 分域四自测案+新例 |

写者指派（G3 行要求）：`cloud_handlers.py`=线 A Mac 主写；`pools_http.py`=线 B
vince-pc 主写；`server.py`/`p03-split-parity.sh`/契约测试文件=共享（协调点清单，
先合方写后合方 rebase-only）。

## 5. 风险与回退

- 回退面：纯搬移提交序列，每任务独立 commit——任一 parity 红即单任务 revert；
- 最大风险=闭包裸名注入漏改（NameError 即红，非静默）；次风险=常量重复定义漂移
  （单一定义源：常量随域走，server.py import，禁止双份）；
- #152 时序风险：若 Mac 侧 #152 先 ready 而评审链未收口，本计划按评审链节奏走，
  实施开工仍等 #152 合入（§0 时序约束）。

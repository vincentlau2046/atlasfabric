# 0.1.5 ③-4 剩余能力块 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (inline, per standing overnight mandate 2026-12-05). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 0.1.5 发布：③-4 四块（云端管理 / 安全深化 / 能力包 / 向导）在 AF 网关 + 新壳控制台落地，替换壳内建设中占位；publish.yml 复核退避已由 #44 落地（8 轮 ≈10min，同一 Task 3 裁决）。

**Architecture:** AF 网关（stdlib-only, CAS JSON 配置域 + schema_version 逐域版本戳）新增各块端点；console 新壳把已移植未接线的 IF 面板重接到 AF-native 客户端与端点；e2e 脚本逐块延长步骤。语义以 IF v7.12.47 行为为对照基线（移植语义，不复制代码）。

**Tech Stack:** Python 3.11 stdlib gateway / TS + no-build console / bash e2e。

**Spec:** docs/architecture/atlasfabric-0.1.1-product-delivery.md（:96-104 0.1.5 范围）+ docs/architecture/slot-12-config.md（迁移白名单 / 鉴权决策表 / S4 版本戳）+ 调研报告（2026-12-05，Explore 代理面上扫描）。

## Global Constraints

- 一切经 PR；main 直推禁止；conventional commits；commit 尾 `Co-Authored-By: Claude Code <noreply@anthropic.com>`；PR 尾 🤖 Generated with [Claude Code](https://claude.com/claude-code)。
- `@atlaswork/*` 0.1.x 只升 patch；本轮 0.1.4 → 0.1.5（版本位 + CHANGELOG 只在最后一个块 PR / 发布 PR 动）。
- 网关 stdlib-only；CAS `expected_revision` → 409 `revision_conflict`；校验失败 → 400 `invalid_config`；新配置域必带 `schema_version`（slot-12 S4）与旧版/未知字段/未来版本/失败不落盘四类用例。
- `base_url` 存储不带 `/v1`（转发自拼）；空 keys 列表 = 全 401（既有语义不回退）。
- 配置/敏感文件权限位：config 0644、secrets/keys 相关 0600；脱敏红线（密钥不打印、不进日志/测试 fixture 用合成值）。
- e2e 隔离 HOME/prefix/root，假凭据，独立端口段；制品脱敏扫描维持。
- token 红线；不碰 IF 生产树与 :8999。

## Round Ruling（2026-12-05，托管裁定）

1. **块序**：P1 云端 → P2 安全深化 → P3 能力包 → P4 向导 + 版本位/CHANGELOG → 发布（tag + publish.yml + registry 三重复核 + 双端 e2e @ 合并提交制品）。P0（publish 退避）已由并行 PR #44 先行落地同一裁决，本计划不再含 workflow 改动。
2. **块计划即时成文**（Ruling）：四块的 ported 面板/客户端已在仓内但未通读；为避免基于未读代码写出虚构接口，每块开工时先派 fresh-context 设计摘要代理（读 ported 面板 + IF 对应实现 + AF 现状），我据其写该块的详细任务节（本文件追加），再 TDD 实施。代价：计划文件非一次性完整；收益：每节接口真实。
3. **adjudication Task 2 已核实在位**（cssIntegrity.test.ts 存在，套件 529 绿，console 0.1.15）——ledger 补记完成。
4. **anomaly 次级区**（壳内仍挂 ③-3 占位文案）：在 P1 console 接线时一并核对异常数据现有出口，裁定去留（数据域 ③-3 已交付，属菜单卫生，不算新能力块）。
5. **并行会话协同**（Ruling）：本机存在并行工作流（PR #44 Task 3 + 开放 PR #46 v1.1.12 收口备注）。协同规则：delivery 文档本轮回让给 #46 作者收口，0.1.5 实施不碰该文件直至发布回填；PR 编号先到先得，同裁决不重复落地；发现撞车以 main 为准、不 revert 他人已并内容。

---

## Task P1: 云端能力块（设计节于开工时按 Ruling 2 追加）

_待块开工时成文：网关 cloud 配置域 + 端点 + console CloudPanel 接线 + e2e 步骤。_

## Task P1: 云端能力块

**裁决（2026-12-05，据设计简报）：**
- **D1 配置域**：新建 `cloud.json` CAS 域（config.py 三件套模式，0644），providers 一级 `{revision, providers: {<name>: {...}}}` + `retired_aliases`。**不用** upstreams 记录扩展（两个概念不混）；**不用** IF 文件字节指纹——`config_fingerprint` = 该 provider 记录规范化 JSON 的 sha256 前 16 hex（逐实体 CAS，避免无关编辑互扰）。
- **D2 路由**：云为第三路由类 `engine → upstream → cloud`（复用 proxy.py 转发；匹配 = 别名 → 注册表精确全名 → 短名，first-wins；可达集 = `model_specs ∪ enabled_models` 地板语义，发现失败不收缩）。新增 `ATLASFABRIC_*_KEY` 命名（AF 不读 IF env）。
- **D3 预设**：`atlasfabric_gateway/cloud_presets.json`（包内数据，随 vendor 拷贝自带；stdlib json）。9 预设同 IF（id/bases/env_var/discovery），**不含** models 目录（P1 剪裁，模型知识来自 discover/manual specs——台账记剪裁）。`<root>/config/cloud_presets.json` 用户覆盖优先。
- **D4 密钥**：`<root>/secrets/cloud_secrets.env`（0600，dotenv，锁内全量重写）；provider 记录存 `key_env_var` 不存明文；key_source = managed/external/unset；加 provider 先写 secret 后写 config（IF 顺序）；`_known_secrets()` 纳入 secrets 文件值。upstreams.json 明文 api_key 为既有 wart，本块不动（台账记）。
- **D5 端点**：IF 路径与响应形状**逐字保留**（11 端点；error-in-200 业务通道、逐 provider 指纹 CAS、DELETE 带 body、probe 词族）——console 客户端 34+29+12 测试钉死的契约即网关验收契约。`GET /admin/cloud/provider-impact` P1 不实现（客户端不调用；台账记）。
- **D6 console 接线**：`api/cloud.ts` 零改动；`PAGES.cloud → CloudPanel`。附带 Ruling 4：`PAGES.anomaly → AnomalyPanel`（面板已移植且吃 AF 原生 /api/anomalies）。
- **剪裁**：后台发现轮询线程 P1 不做（discovery_interval 存而不用；发现 = discover/reload 按需）——台账记。

**Files:**
- Create: `packages/product/gateway/atlasfabric_gateway/cloud.py`（PresetsStore + CloudConfig CAS + SecretsStore + registry/别名/地板 + 指纹）
- Create: `packages/product/gateway/atlasfabric_gateway/cloud_presets.json`
- Create: `packages/product/gateway/tests/test_cloud.py`（+ `test_cloud_http.py`）
- Modify: `packages/product/gateway/atlasfabric_gateway/server.py`（cloud 端点 + 第三路由类 + _known_secrets 扩展）
- Modify: `packages/console/src/shell/Shell.tsx`（cloud/anomaly 两占位接线）
- Modify: `scripts/acceptance/product-e2e.sh`（步 18-20）
- Plan/Ledger: 本文件 + workspace ledger

**Interfaces:**
- Consumes: config.py CAS 三件套模式；proxy.py 转发；obs._known_secrets；console `api/cloud.ts` IF 形状契约（钉死，不改）。
- Produces: `/admin/cloud/*` 11 端点中 10 个（provider-impact 缓）；第三路由类；`cloud.json`/`cloud_secrets.env`/`cloud_presets.json` 三文件布局；e2e 步 18-20。

- [x] **Step 1: cloud.py 骨架 TDD**——CloudConfig 读写/CAS 409/损坏 fail-closed/未知字段保留；SecretsStore 0600 + dotenv 原子重写；预设加载（包内默认 + 用户覆盖）。
- [x] **Step 2: 注册表语义 TDD**——floor（specs ∪ enabled_models 不收缩）、别名校验（字符集/保留前缀 ATLASFABRIC-?/冲突/退役）、指纹（记录哈希，编辑即变、无关编辑不变）。
- [x] **Step 3: 端点 TDD**（test_cloud_http.py）——10 端点请求/响应逐字段对照 console 客户端钉死形状；加 provider 先 secret 后 config；删 provider 退役别名；provider-update 指纹 409 `config_conflict` + probe 词族；provider-alias 窄 409。
- [x] **Step 4: 第三路由类 TDD**——engine → upstream → cloud 顺序；别名/短名解析；不可达 → 404 no_route（不静默 fallback）；云转发走 proxy.py；脱敏（secrets 值进 _known_secrets）。
- [x] **Step 5: 全套件绿**（gateway py3.11.18 + console 不动套件仍绿）。
- [x] **Step 6: Shell 接线**（cloud/anomaly 两页）+ console 套件绿。
- [x] **Step 7: e2e 步 18-20**（预设非空 → preset+manual 双路径加 provider（fake key、stub 为 base）→ 云路由推理打 stub → provider-models enable → 删除退役）→ 双端跑绿。
- [x] **Step 8: PR → 合并 → 台账**。

## Task P2: 安全深化块（0.1.5）

调研简报锚点：console `api/security.ts` + `schema.ts:2986-3051`（IF api-spec 契约钉死）+ `SecurityPanel.tsx`（已迁未接线）；IF 语义源 v7.12.47 `security/key_store.py`、`security/admin.py`、`handler.py:2412-2600`。

**裁断（本块 D1-D6）**
- **D1 存储形态**：keys 留在 CAS `keys.json`（AF config-plane 语义：0600 文件明文、管理页整表编辑，与 IF digest-only vault 语义的偏差记账）；条目扩展 `{id, key, name?, created_at?, expires_at?, enabled?}`（旧条目缺字段容忍）。policy 独立新 CAS 域 `security.json` `{revision, security:{policy}}`，避免与 keys 整表 PUT 双写冲突。
- **D2 policy 两态**：`all`（默认，鉴权生效；空 keys 仍全 401 fail-closed 不变）/`off`（数据面跳过鉴权，仍记账）。IF 的 `pools` 三态与迁移宽限裁掉（无 legacy 层）。
- **D3 `/admin/security/*` 四端点**（形状 = schema.ts）：GET `status` → `{active, policy, enforced, key_count, password_set:false, keys:[{id,name,created_at}]}`（元数据 only，无明文无 digest）；POST `enable` `{enforce, key_name?}` → policy 写 + 空表自动发首把（`sk-af-`+token_urlsafe(32)，明文一次性 + `Cache-Control: no-store`）；POST `keys` `{name?}` → 生成，同名 400；POST `keys/revoke` `{id}` → 硬删，404 `key {id} 不存在`。错误词族：400 `invalid request`/`invalid key name`/`invalid model scope` 不适用（无 scope）、409 不用（本族无 CAS 冲突语义，写走进程锁）。
- **D4 数据面升级**：`enabled=false` / `expires_at` 已过期 → 401 `invalid_api_key`（对外契约不变，原因入异常账）；`expires_at` 仅要求数据面拒绝（PUT 配置语义允许预置过期时间，IF「必须在未来」的偏差记账）。
- **D5 审计列**：requestlog 增 `key_name`（JSONL + SQLite，PRAGMA 检查幂等 ALTER），401 行携带命中的 key 名；本项为 P2 指定切割线（schema 搅动风险超预期时记账后移）。
- **D6 console 只接线**：Shell.tsx security → SecurityPanel（挂载适配同 CloudPage）；schema.ts 类型不动（gateway 只回 all|off|null，pools 分支自然死）；面板若含口令 UI 则隐藏（口令/会话/CSRF 全套裁掉——回环威胁模型裁定）。

- [x] **Step 1: config.py keys 域字段 TDD**——扩展字段往返、旧条目容忍、`_validate_keys` 收紧（name ≤100 无控制字符、expires ISO timezone-aware、enabled 布尔）；security.json CAS 域三件套（读默认 policy:null、409、损坏 fail-closed、load_root 纳入）。
- [x] **Step 2: /admin/security/* TDD**（test_security_http.py）——status/enable/keys/revoke 逐字段对照 schema.ts；enable 空表首把一次性明文 + no-store 头；revoke 后 status 元数据消失；policy 写入 security.json 经 CAS。
- [x] **Step 3: 数据面 TDD**——policy off 放行（仍记账）、enabled=false 401、过期 401、生成 key 可直接推理；异常账带原因。
- [x] **Step 4: requestlog key_name 列 TDD**——401 行与正常行均带 key 名；旧库幂等迁移。
- [x] **Step 5: console 接线**（Shell.tsx）+ console 套件绿；全套件绿（gateway）。
- [x] **Step 6: e2e 步 21**（status 初态 → enable 首把一次性 → create/revoke → off 放行 → 复 enable）→ Mac 跑绿。
- [x] **Step 7: PR → 合并 → 台账**。


## Task P3: 能力包块（0.1.5）

调研锚点：console `api/packs.ts`（8 函数就位）+ `schema.ts:2558-2680`（形状钉死）+ `PacksPanel.tsx`（13 态渲染、3s 轮询、显式确认卸载）。核心重定义：IF「manifest → models.d YAML → 注册表」桥改为 **「manifest → engines.json engine spec（CAS）→ 既有引擎路由」——数据面零新路由代码**。

**裁断（E1-E8）**
- **E1 目录**：gateway 包内 `packs_catalog.json`（cloud_presets 同模式，损坏 fail-closed），仅一个 `llm.stub-echo` 演示包（免下载；launch_argv 模板 `{python}`/`{port}` 占位，{python}=sys.executable）。配套 `atlasfabric_gateway/_stub_engine.py`（stdlib 桩引擎，/healthz + chat 回 `atlasfabric-pack-ok`）随产品发布。
- **E2 manifest AF 子集**：pack_id（`<capability>.<name>`、capability 7 枚举）、pack_version、model{id, parameter_count_b}、runtime{engine, launch_argv[]}、resources{gpu_role∈exclusive|shared|none, disk_mb}、lifecycle{mode:"on_demand"}；未知键任何层级拒绝（对齐 IF fail-closed）。
- **E3 状态机**：`data/packs-state.json`（PackStore）+ `data/packs-policy.json`（PolicyStore）；实现 stage 子集 preflight→preparing_runtime→writing_config→installed + failed/removing/removed；失败行带 reason/kind/message/action；进行中实时覆盖。
- **E4 端点**（形状 = schema.ts）：GET catalog/status/policy、POST policy（越界 400 invalid_config）、POST install（400 形态/404 unknown_pack_id/409 已装或在装/422 admission {error,message,decision}/202 {pack_id,status:"preflight"} 后台线程推进）、GET uninstall-preview（{affected_pools:[]} 诚实零）、POST uninstall（confirmed≠true → 409 {affected_pools:[]} 安全默认——比 IF「无候选即执行」更保守，记账；confirmed → 停引擎 + CAS 移除 engines.json 条目 + state removed → 200 {pack_id,status:"removed",affected_pools:[]}）。
- **E5 准入两维**：平台（目录 platforms 收窄， darwin/linux 皆过）+ 资源（disk_usage ≥ disk_mb、parameter_count_b ≤ policy 上限 → 422 decision{dimension,...}）；SBPL 沙箱维裁。
- **E6 桥**：安装事务末尾 engine spec `{type:"generic", models:[model.id], port:空闲端口, gpu_role, launch:{argv:解析后}, ready_timeout:10}` 经 `_validate_engines` + `_engine_upstream_model_conflicts` 复用校验后 CAS 写 engines.json；**记账先于响应**：state 先登记所有权，engines.json 写失败 → failed 行（reason/kind/message/action）。
- **E7 卸载在途**：engine 分支前置检查 pack state removing → 503 `pack_uninstalling`（IF handler.py:862-871 语义）；卸载序列 = state removing → EngineManager.stop（EngineOpError 尽力吞）→ CAS 移除 → state removed。
- **E8 策略默认**：`{max_model_parameters_b: 65536, system_reserved_memory_mb: 8192}`（AF 裁定，IF 默认值未从源码证实）；范围校验 [1024, 65536] 两字段。
- 裁掉：custom 安装（依赖 llama.cpp 校验链）、真实下载器（接口留 fetcher 注入位）、TTS/ASR/OCR 目录项（IF 自身模板未实现）、resident 生命周期。

- [x] **Step 1: packs.py 域 TDD**——目录加载 fail-closed、manifest 严格解析（未知键拒）、state/policy store、stage 推进。
- [x] **Step 2: 端点 TDD**（test_packs_http.py）——七端点逐字段对照 schema.ts；错误契约（400/404/409/422/202）；准入拒绝 decision；卸载 409/200 序列。
- [x] **Step 3: 桥 TDD**——install 后 engines.json 出现 spec（revision+1、模型冲突 fail-closed 422/400）；卸载后消失；stub 引擎可 start/stop。
- [x] **Step 4: console 接线**（Shell packs → PacksPanel）+ 套件绿。
- [x] **Step 5: e2e 步 22**（catalog → install 202 → 轮询 installed → 引擎出现 → start → 数据面 200 → stop 503 → preview/409/removed → 重装路径）→ Mac 跑绿。
- [x] **Step 6: PR → 合并 → 台账**。

## Task P4: 向导块 + 0.1.5 版本位 + CHANGELOG

**裁决（W1–W6，简报 + 消费方 WizardPanel/PacksPanel 源码对账后定）：**

- **W1 端点只两个**：`GET /admin/deploy/options` + `GET /admin/deploy/search`。
  `/admin/deploy/download(+status)`、`/admin/models/set-autostart`、`/deploy`、
  `/pull`、`/local-models` 全裁——HTTP 层不注册（404 即契约）。
- **W2 options AF 适配**：capabilities 恒定全集 5；engines 恒列三框架 id
  （llama_cpp/vllm/sglang，schema 枚举内），`available` = engines.json 存在
  `type` 相等的声明（AF 引擎=用户声明 argv，不做 PATH/二进制探测收窄）；
  platform 有界 `nvidia-smi -L`（3s，GPU 行；失败按 false）；deployment_modes
  三引擎均仅 `["packs-catalog"]`——GGUF 下载链路与 local-dir 本版本全裁，
  UI 不得开启走不通的通道（面板 step③ `wired` 判定天然只放行 packs-catalog，
  点击即 deep-link 能力包页，P3 已建）。
- **W3 search verbatim 移植** IF `proxy/deploy_wizard.py`：PUT dolphin、
  transport 注入、5s 超时、单行垃圾跳过归一化、invalid_request→400 /
  search_failed→502、`Cache-Control: no-store`。UI 本版本不可达（step④ 依赖
  已裁的 local-gguf），契约面先行，下载器落地即接（记账：代价=本版 search
  无 UI 入口）。
- **W4 控制台接线**：wizard 路由 → `WizardPage`（`WizardPanel`
  onClose/onGoCatalog → navigate("packs")；Card 自带「关闭」钮即出口）；
  packs 页 `onOpenWizard` → navigate("wizard")（头部「部署向导」入口成活，
  深链闭环 packs→wizard→packs）；次级区「建设中」徽章全撤（五路由皆真实页，
  徽章即谎报）。
- **W5 版本位**：packages/product/package.json 0.1.4→**0.1.5** + e2e 缺省
  tgz 路径同步 + CHANGELOG 四块条目（云端/安全/能力包/向导）。
- **W6 e2e 步骤 23**：options 形状（capabilities 5 / engines 3 /
  platform.os=darwin / nvidia false / modes 仅 packs-catalog）+ search 缺
  q → 400 invalid_request + no-store 头；search 200/502 路径单测覆盖
  （transport 注入），e2e 不出网。

**Files:** Create `atlasfabric_gateway/deploy_wizard.py`、
`tests/test_deploy_wizard.py`、`tests/test_deploy_wizard_http.py`；
Modify `server.py`（两 GET 路由）、`Shell.tsx`、`PacksPanel` 调用处（Shell 传
onOpenWizard）、`packages/product/package.json`、`CHANGELOG.md`、
`scripts/acceptance/product-e2e.sh`。

- [x] **Step 1: 域 TDD**——options 形状/available 派生/nvidia 注入；search
  归一化/参数门/transport 失败/行垃圾跳过。
- [x] **Step 2: HTTP TDD**——两路由 + no-store + 错误契约；全仓 suite 绿。
- [x] **Step 3: console 接线**——WizardPage + onOpenWizard + 徽章撤除 +
  shell 测试更新；tsc/vitest/lint 绿。
- [x] **Step 4: 版本位 + CHANGELOG + e2e 步骤 23**。
- [x] **Step 5: 制品重建 + 全量 e2e 绿 → PR → 合并 → 台账**。
- [x] **Step 6: 全分支（P1–P4）新上下文终审 → 发布链**。
  - 终审（2026-12-06）：裁决 NO → 单轮 TDD 修复通道（fix/015-review → PR #53 合入 6ac8eed，4C+7I RED→GREEN，gateway 270/270 + console 530/530 + 双端 e2e 23/23）。
  - 发布链完成：tag v0.1.5@6ac8eed → GitHub Release（附件原件）→ publish.yml run 47549625277（npm publish --provenance 落库，sigstore logIndex 4273661541；仅 registry 复核窗 8 轮超时判 failure，未重发避免 409）→ registry 三验：npm view 0.1.5 在库、registry 原件 sha256 `f43fd936…` 与验收制品逐字节一致。

## Review Focus（全轮）

- 密钥形态：任何新端点/日志/测试不得落真实密钥；响应脱敏沿用 _known_secrets（新配置域的 secrets 必须纳入脱敏集）。
- CAS 竞态：新配置域并发写必须 409 而非后写胜；失败不落盘。
- 权限位：secrets/keys 新文件 0600；打包白名单禁入用户配置。
- 空态语义：empty 列表语义与 IF 对照（如空 keys=全 401、空 providers=无云路由）——不得静默放行。
- e2e 新步骤必须可重复（幂等）且隔离（临时 HOME/端口）。

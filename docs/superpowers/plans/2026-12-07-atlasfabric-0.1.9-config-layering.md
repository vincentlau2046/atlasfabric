# AtlasFabric 0.1.9 配置分层与能力门禁 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **编号勘误（2026-12-07，vince-pc 接手时落盘）**：本块工作名曾为「0.1.8」——Mac 端写计划时 npm latest 尚为 0.1.7。实况：0.1.8 已被数据面收尾（#63，2026-12-07 发布）占用；按路线图既定裁决「合入序即版本序」，本块发布号为 **npm 0.1.9**。原排 0.1.10 的引擎交付块经用户裁决退场（PR #65 不合入），PR #64 的 v2 编号映射表随之作废。文中残余「0.1.8 patch 序列」字样均按本注解读作 0.1.9。

**Goal:** 配置内部按「可携带 profile / 机器绑定 binding」分层，导入按目标机器分类，控制台按能力声明与健康状态渲染——根治跨机部署时"别的机器的内容混进来"与"面板有壳没魂"两类问题。

**Architecture:** 网关装载层做 profile⨝binding 解析（缺 binding 的上游存在但不参与路由）；端点（上游事实）与 ingress（接入端声明）分离，`/v1/messages` 按统一判定序走 直通/桥接/显式404；凭据值移入 `secrets/` 只存引用；`/api/status` 增加 capabilities 与逐上游健康；UI 全部数据取自 live API 并按 capabilities 门控渲染。

**Tech Stack:** 现有 vendored Python 网关 + 无构建控制台 bundle（变更同仓同 PR）。

**Spec:** 本文档即规格（用户裁决 2026-12-07，Mac 端 0.1.7 验收发现驱动；裁决原文见「背景」）。

## 背景与用户裁决

Mac 端 0.1.7 验收时发现（2026-12-07）：

1. 0.1.6 的 IF 导入把 GPU 机器的引擎拓扑原样搬进 Mac 配置——12 个上游中 9 个是本机死端点（8 个 NInfer/vLLM/SGLang/llama.cpp 引擎端口 + ollama），控制台模型目录据此展示了一堆不属于本机的模型；
2. 控制台在无 GPU 的 darwin-arm 上全量渲染 CUDA 重置、vLLM/SGLang/GGUF 装机、能力包、部署向导等面板（`/api/engines` 为空、`/api/gpu` 为 unavailable 仍照常渲染空壳）；
3. 上游列表无逐条本机健康标注，死端点与活端点在 UI 上无法区分；
4. 控制台标题与部分文案仍是 "InferFabric" 等旧域命名。

用户裁决（2026-12-07，逐字结论）：

- 软件与配置分离的原则 AF 已做对一半（npm 包零状态 + 数据目录分离 + 平台 vendored runtime），**缺的是配置内部分层**：可携带定义与机器绑定必须分开，否则跨平台/跨设备部署必然复现串机问题；
- UI 需要的是**能力门控**（网关声明本机能力，UI 按声明渲染），不是平台硬编码判断；
- **anthropic 配置语义（同日第二批裁决）**：云端模型导入时 anthropic 的配置行为改变——**不再与「云端是否有 anthropic 协议 URL」绑定**，而是「是否支持接入端（如 Claude Code）的接入」这一选择。配置了 anthropic 的情况下：云端若为 OpenAI 协议 only，网关必须提供协议转化；若配置了双端点（openai_base + anthropic_base），则直接转发（原生直通）。
- A（分层）+ B（导入分类）+ C（能力门控与健康）走 **0.1.8 patch 序列、兼容旧配置**；D（视觉整修）单独排期，不入本版。

### anthropic 接入语义的 0.1.7 现状（代码已核实，Mac 0.1.7）

- 普通 upstream / 引擎分支（`server.py:1508`）：`/v1/messages` 无条件可达——未声明 `anthropic_native` 即自动走 0.1.6 桥（anthropic→openai 转换，`translate_mod`）；声明 `anthropic_native` 则 verbatim 直通（`server.py:1453`）。实例：Mac requests.db 中 `/v1/messages gpt-6.2-sol → cloud-atlaswork 200` 即桥接产出。
- 托管云 provider 分支（`server.py:1397` 注释、`:1488`）：**per-protocol base 即协议声明，不转换**——`/v1/messages` 可达性绑定于 `anthropic_base` 是否配置，未配置即不可达。
- 两分支语义不一致，即本裁决要统一的问题面。

## 事实基线（Mac 0.1.7 已核实，实施者无需重查）

- `~/.atlasfabric/config/upstreams.json`：`{revision:int, upstreams:{<name>:{api_key, base_url, models[]}}}` —— **凭据明文与配置同文件**（结构探测证实；值未复制）。
- `~/.atlasfabric/config/keys.json`：`{revision:int, keys:[{id, key}]}` —— 客户端键明文同文件。
- 网关路由面（`gateway/atlasfabric_gateway/server.py`）：`GET /healthz`、`GET /`（控制台 bundle）、`GET /api/status|engines|gpu|requests|anomalies|metrics`、`GET /metrics`；管理面 `GET/PUT /admin/upstreams`、`GET/PUT /admin/keys`、`GET/PUT /admin/engines`、`POST /admin/engines/switch|ops/reconcile|ops/reset|security/*|packs/*|cloud/*`、`/admin/import/preview|apply`、`GET /admin/deploy/*|packs/*|cloud/presets`；管理面有 local guard。
- 控制台为单一 bundle（约 1.5MB，`console/index.html`），引用上述全部 `/admin` 面；总览仅由 `/api/status|engines|gpu` 渲染；无逐上游健康、无能力门控。
- Mac 探测（2026-12-07）：8 个 `127.0.0.1` 引擎端口与 ollama `:11434` 全部不可达；`cloud-opencodex`（本机 :10100）与 `cloud-atlaswork` 真实请求 200 可用；`/api/engines` → `{"engines":{},"switch_target":null}`；`/api/gpu` → `source:"unavailable"`、字段全 null。
- 请求记录未串机（`data/requests.db` 仅本机请求）。

## 设计

### A1 上游 schema 分层（核心）

- `config/profiles.json`（**可携带**，可导出/同步）：

  ```json
  {"revision": 1, "profiles": {"<id>": {
    "kind": "engine|cloud",
    "models": ["…"], "credential_ref": "secrets 相对名|null",
    "ingress": {"openai": true, "anthropic": true},
    "enabled": true, "source": "builtin|if-import|user", "note": ""}}}
  ```

- `config/bindings.json`（**机器绑定**，每机一份，默认不随导出/同步走）：

  ```json
  {"revision": 1, "bindings": {"<profile_id>": {
    "openai_base_url": "…",
    "anthropic_base_url": "…|缺省",
    "host_scope": "this-host"}}}
  ```

- **端点与接入是两个概念**（用户裁决 2026-12-07）：
  - `bindings` 里的端点是**上游事实**（它原生说什么协议：openai 必有，anthropic 可选——双端点即「双端口」）；
  - `ingress` 是**接入端声明**（管理员选择是否向该协议的客户端开放，如 `anthropic: true` = 允许 Claude Code 类客户端经此上游服务），**不从端点推导**。
- 装载规则：有效上游 = `profiles ⨝ bindings`（`enabled` 且 `openai_base_url` 存在）；binding 缺失 → 上游可见但状态 `unbound`，**不参与路由**。别名与 `fabric-` 前缀保留规则不变。
- 兼容迁移：0.1.7 旧 `upstreams.json` 首启自动拆分为两文件，原文件改名 `.bak` 保留；回滚 0.1.7 后旧文件继续可用（迁移不得破坏旧读路径）。迁移必须覆盖「0.1.7 配置 → 0.1.8 首启 → 回滚 0.1.7 仍可用」闭环测试。旧字段映射：`anthropic_native:true` 且有 anthropic 端点 → 双端点直通；无 `anthropic_base` → 仅 openai 端点；`ingress.anthropic` 默认 `true`（保持 0.1.7 普通 upstream 分支行为）。

### A1b 统一 anthropic 接入语义（路由行为，用户裁决 2026-12-07）

`/v1/messages` 请求（任一分支——普通 upstream、引擎、托管云 provider——统一同一判定序）：

1. `ingress.anthropic == false` → 显式 404（带原因），**不静默回退**到其他上游；
2. binding 有 `anthropic_base_url`（双端点）→ **原生直通**（verbatim，egress 用上游自己的 x-api-key + anthropic-version，0.1.7 契约不变）；
3. 仅 `openai_base_url`（OpenAI only）→ **网关桥接**：请求 anthropic→openai、响应与 SSE 事件 openai→anthropic（复用 `translate_mod` 与既有 bridge 写回路径），错误映射走 `map_upstream_error`。

- 该裁决把托管云分支从「per-protocol base 绑定、不转换」改为与普通 upstream 分支同判（`server.py:1397` 的分支注释与行为随之废止）；
- `anthropic_native` 标志被「anthropic 端点存在 ⇔ 直通」吸收，不再独立配置；
- `/v1/chat/completions` 语义不变（openai 端点直达）；
- 模型能力记录（`server.py:1009` 的 `anthropic: bool(anthropic_base)`）改为由 `ingress.anthropic` 声明驱动，不再从 URL 推导。

### A2 凭据外移（同 patch）

- 上游凭据值移入 `secrets/<credential_ref>`（0600），profiles 只存引用；`keys.json` 同样只存 `{id, ref, 识别用摘要}`，值进 `secrets/`。
- 管理面 PUT 写路径同步改为「写 secrets + 存引用」；local guard 与审计行为不变。具体摘要字段取形由实施者按现有 keys 结构定，原则：**任何配置文件/导出物中不再出现凭据明文**。

### A3 配置初始化、模板与 CLI 文档（用户裁决 2026-12-07 第三批：配置与代码隔离）

- **通用工具逻辑**：配置的交付形态 = CLI 文档 + 配置模板，不是实例配置本身。全新安装必须有零起点路径。
- `atlasfabric init`（或等价子命令）：生成配置脚手架——`profiles.json` / `bindings.json` / `keys.json` 模板，含注释化示例条目、占位端点（如 `https://your-provider.example/openai`）、合成示例 key；模板即字段参考的最小载体。
- CLI 配置文档：配置 schema 字段参考（A1 的 profiles/bindings/ingress 语义、端点与接入分离）经 `atlasfabric config --help` 或等价入口可查。
- **零实例配置规则**：仓与发布制品不携带任何真实实例配置（已核实仓内无真实端点/凭据——2026-12-07 git grep 扫描，保持并加防回归断言）；一切示例/fixture 用合成占位；真实配置进入产品的唯一路径 = 用户自有的导入流程（B 节）。
- **每端独立迁移（用户第三批裁决补充，2026-12-07）**：Mac 与 vince-pc 各自独立迁移**本机**配置——导入/迁移仅作用于本机数据目录；产品**不提供**跨机配置复制路径（不得把一端配置当制品发给另一端）；跨机一致的只有 schema 与模板。0.1.9 数据面导入同此原则。
- **配置对比（用户第三批裁决补充）**：`atlasfabric config diff`（或等价 CLI/admin 端点，UI 后置）两级对比——① 本机配置 vs 当前 schema/模板（升级漂移检测）；② 跨端对比经**脱敏导出**：profiles 层明文可携（两端应一致）、bindings 只出形状（两端应不同）、secrets 只出指纹。把「哪些该同、哪些该不同」变成可检查项。
- **配置不是代码**：配置不走 git/PR 流（仓内只有模板与文档）；配置变更历史由网关 revision/账本自管（沿 `revision` 字段思路延伸）。

### B 导入分类

- `/admin/import/preview|apply` 与 CLI 导入：IF **本地引擎** upstream 默认 `enabled:false` + `source:"if-import"` + note 标注来源机器；云 upstream 正常导入为 profile+binding。
- **anthropic 接入声明随导入落值**（第二批裁决）：云 profile 默认 `ingress.anthropic: true`（与 0.1.7 普通 upstream 分支行为一致，Claude Code 开箱可用）；IF 配置中带 anthropic URL 的供应商迁移为双端点（自动原生直通）。preview 必须逐条展示：分类结果、`ingress.anthropic`、将走**直通**还是**桥接**，用户确认后才 apply。
- 导入后管理员可在 UI 改 `ingress.anthropic`（关闭即该上游对 `/v1/messages` 显式 404）。

### C 能力门控与健康标注

- `GET /api/status` 增加：
  - `capabilities: {engine_domain: bool, gpu: bool}`（engine_domain 按引擎域实现存在与是否有引擎实例判定；gpu 按 `/api/gpu` source）；
  - `upstreams_health: [{id, state: ok|down|unbound|disabled, last_checked}]`。
- 周期健康探测：探测方式 = 上游 `/v1/models` 或 TCP 探活（云/本地同规则），间隔复用现有健康检查配置（如无则新增，默认 60s），失败退避；探测不得阻塞转发路径。
- UI：
  - 上游列表逐条健康徽标（ok/down/unbound/disabled），down/unbound 条目的操作置灰；
  - 云/上游编辑面板的 anthropic 区改为**接入声明**语义：`支持 Anthropic 客户端（Claude Code）` 开关 + 可选 anthropic 端点字段（双端点）+ 派生模式显示（直通/桥接/关闭）；
  - GPU/引擎/能力包/装机向导面板按 `capabilities` 渲染——无能力折叠不渲染空壳，总览空域显示「本机未启用」而非空表；
  - 所有面板数据一律取自 live API（现状已满足，保持）。

### C1 命名清理（小项，随本版）

- 控制台标题 `InferFabric Console` → `AtlasFabric Console`，bundle 内 IF 残留文案一并清理（仅命名与文案，不改布局）。

## 任务分解

顺序 A1 → A1b → A2 → B → C 后端 → C 前端 → C1，每项独立可验（TDD，先测后码）：

### Task 1: A1 schema 分层

schema（profiles+bindings+ingress）、自动迁移（含 `.bak`、旧字段映射与回滚兼容用例）、装载与 `unbound` 语义、admin GET/PUT 改造

### Task 2: A1b 统一 anthropic 接入语义

三分支同判定序、ingress=false 显式 404、双端点直通、OpenAI-only 桥接（含 SSE 转换与错误映射用例）

### Task 3: A2 凭据外移

凭据外移（0600、admin 写路径、导出物无明文的断言测试）

### Task 4: B 导入分类

导入分类（preview/apply 用例：引擎条目默认禁用 + 来源标注 + ingress/直通桥接展示）

### Task 5: C 后端能力与健康

capabilities、upstreams_health、周期探测与退避（含探测不阻塞转发的用例）

### Task 6: C 前端门控渲染

能力门控渲染、健康徽标、接入声明开关与直通/桥接模式显示、空域折叠

### Task 7: C1 命名清理

控制台标题 `InferFabric Console` → `AtlasFabric Console`，bundle 内 IF 残留文案清理（仅命名与文案）

### Task 8: A3 配置脚手架与文档

`init` 脚手架 + CLI 配置文档 + 零实例配置防回归断言（依赖 Task 1 的 schema 定稿）

## 全局约束

- 0.1.8，patch 序列；**兼容旧配置**：首启自动迁移 + 备份，读路径识别旧格式。
- 不触碰 0.1.7 数据面鉴权契约（header 优先级语义、egress 凭据规则一字不动）；不动转发核心。**例外（用户裁决 2026-12-07 第二批）**：A1b 按裁决变更托管云分支「per-protocol base 绑定、不转换」的行为与 `anthropic_native` 独立声明语义——这是本版的既定意图，不属于违约改动。
- 凭据明文不得出现在任何配置文件、导出物、日志、测试 fixture。
- **配置与代码隔离（用户第三批裁决）**：仓与制品零实例配置；模板与 CLI 文档是配置的交付形态，实例配置只存在于用户数据目录。
- IF 生产树只读红线不进；不改 InferFabric 仓任何内容。
- 发布无需当次授权（授权边界修正 2026-12-07：npm publish 按发布链纪律自动执行）；发布链纪律照旧：合入 main 后重打制品（CHANGELOG 在 tgz 内）、双端对同一最终 tgz（sha256）验收、registry 元数据先于 blob 传播、CI 不重打包不替代制品。升级两端生产实例须审批。
- 版本迭代约束：patch 位自主、每轮一个 patch；本计划已获用户裁决按 patch 走。

## Review Focus

- 迁移闭环：0.1.7 配置 → 0.1.8 首启 → 回滚 0.1.7 —— 三步都必须可用（最常见的回归点）。
- `unbound` 上游绝不能被路由选中（A/B 测试流量在此平台上，选错即断流）。
- **anthropic 接入判定序**：ingress=false 必须显式 404 不静默回退；双端点直通**绝不能**经过 translate（逐字节 verbatim）；OpenAI-only 桥接的 SSE 事件流不得丢 tool_use/usage/stop_reason，错误映射保持 anthropic 形状。三分支（upstream/引擎/托管云）必须走同一判定序——统一是本次裁决的核心，任一分支私改即回归。
- 凭据不出现在 GET /admin 响应、错误消息、日志与导出物中。
- 模板/示例/fixture 不得出现真实端点或凭据形值（防回归扫描断言，A3）。
- 健康探测对死端点（连接拒绝 vs 超时）的收敛速度与退避，不得拖慢转发与启动。
- capabilities 误判（有 GPU 的 linux 端误折叠 GPU 面板 / 无 GPU 端误渲染）——以 `/api/gpu` source 为唯一事实源。

## 协作字段（协议首帖）

- **scope**：A1/A2/B/C/C1（本计划）；**branch**：`docs/018-config-layering`（本 PR，计划先行，实现同分支续提）；**base**：`1206e49`
- **owner（实现主写）**：vince-pc；**Mac 端**：评审 + 双端验收 Mac 侧
- **release-owner**：实现合入后由用户当次指定
- **非目标**：视觉整修（另行立项）、模型池、IF 仓变更、A/B 流量切换（用户自管）

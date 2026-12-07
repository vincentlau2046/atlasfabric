# AtlasFabric 0.1.8 配置分层与能力门禁 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 配置内部按「可携带 profile / 机器绑定 binding」分层，导入按目标机器分类，控制台按能力声明与健康状态渲染——根治跨机部署时"别的机器的内容混进来"与"面板有壳没魂"两类问题。

**Architecture:** 网关装载层做 profile⨝binding 解析（缺 binding 的上游存在但不参与路由）；凭据值移入 `secrets/` 只存引用；`/api/status` 增加 capabilities 与逐上游健康；UI 全部数据取自 live API 并按 capabilities 门控渲染。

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
- A（分层）+ B（导入分类）+ C（能力门控与健康）走 **0.1.8 patch 序列、兼容旧配置**；D（视觉整修）单独排期，不入本版。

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
    "kind": "engine|cloud", "protocol": "openai|anthropic|ollama",
    "models": ["…"], "credential_ref": "secrets 相对名|null",
    "enabled": true, "source": "builtin|if-import|user", "note": ""}}}
  ```

- `config/bindings.json`（**机器绑定**，每机一份，默认不随导出/同步走）：

  ```json
  {"revision": 1, "bindings": {"<profile_id>": {"base_url": "…", "host_scope": "this-host"}}}
  ```

- 装载规则：有效上游 = `profiles ⨝ bindings`（`enabled` 且 binding 存在）；binding 缺失 → 上游可见但状态 `unbound`，**不参与路由**。别名与 `fabric-` 前缀保留规则不变。
- 兼容迁移：0.1.7 旧 `upstreams.json` 首启自动拆分为两文件，原文件改名 `.bak` 保留；回滚 0.1.7 后旧文件继续可用（迁移不得破坏旧读路径）。迁移必须覆盖「0.1.7 配置 → 0.1.8 首启 → 回滚 0.1.7 仍可用」闭环测试。

### A2 凭据外移（同 patch）

- 上游凭据值移入 `secrets/<credential_ref>`（0600），profiles 只存引用；`keys.json` 同样只存 `{id, ref, 识别用摘要}`，值进 `secrets/`。
- 管理面 PUT 写路径同步改为「写 secrets + 存引用」；local guard 与审计行为不变。具体摘要字段取形由实施者按现有 keys 结构定，原则：**任何配置文件/导出物中不再出现凭据明文**。

### B 导入分类

- `/admin/import/preview|apply` 与 CLI 导入：IF **本地引擎** upstream 默认 `enabled:false` + `source:"if-import"` + note 标注来源机器；云 upstream 正常导入为 profile+binding。
- preview 输出必须逐条展示分类结果与默认动作，用户确认后才 apply。

### C 能力门控与健康标注

- `GET /api/status` 增加：
  - `capabilities: {engine_domain: bool, gpu: bool}`（engine_domain 按引擎域实现存在与是否有引擎实例判定；gpu 按 `/api/gpu` source）；
  - `upstreams_health: [{id, state: ok|down|unbound|disabled, last_checked}]`。
- 周期健康探测：探测方式 = 上游 `/v1/models` 或 TCP 探活（云/本地同规则），间隔复用现有健康检查配置（如无则新增，默认 60s），失败退避；探测不得阻塞转发路径。
- UI：
  - 上游列表逐条健康徽标（ok/down/unbound/disabled），down/unbound 条目的操作置灰；
  - GPU/引擎/能力包/装机向导面板按 `capabilities` 渲染——无能力折叠不渲染空壳，总览空域显示「本机未启用」而非空表；
  - 所有面板数据一律取自 live API（现状已满足，保持）。

### C1 命名清理（小项，随本版）

- 控制台标题 `InferFabric Console` → `AtlasFabric Console`，bundle 内 IF 残留文案一并清理（仅命名与文案，不改布局）。

## 任务分解

顺序 A1 → A2 → B → C 后端 → C 前端 → C1，每项独立可验（TDD，先测后码）：

- [ ] **Task 1（A1）** schema、自动迁移（含 `.bak` 与回滚兼容用例）、装载与 `unbound` 语义、admin GET/PUT 改造
- [ ] **Task 2（A2）** 凭据外移（0600、admin 写路径、导出物无明文的断言测试）
- [ ] **Task 3（B）** 导入分类（preview/apply 用例：引擎条目默认禁用 + 来源标注）
- [ ] **Task 4（C 后端）** capabilities、upstreams_health、周期探测与退避（含探测不阻塞转发的用例）
- [ ] **Task 5（C 前端）** 能力门控渲染、健康徽标、空域折叠
- [ ] **Task 6（C1）** 命名清理

## 全局约束

- 0.1.8，patch 序列；**兼容旧配置**：首启自动迁移 + 备份，读路径识别旧格式。
- 不触碰 0.1.7 数据面鉴权契约（header 优先级语义一字不动）；不动转发核心。
- 凭据明文不得出现在任何配置文件、导出物、日志、测试 fixture。
- IF 生产树只读红线不进；不改 InferFabric 仓任何内容。
- 发布须当次用户授权；发布链纪律照旧：合入 main 后重打制品（CHANGELOG 在 tgz 内）、双端对同一最终 tgz（sha256）验收、registry 元数据先于 blob 传播、CI 不重打包不替代制品。
- 版本迭代约束：patch 位自主、每轮一个 patch；本计划已获用户裁决按 patch 走。

## Review Focus

- 迁移闭环：0.1.7 配置 → 0.1.8 首启 → 回滚 0.1.7 —— 三步都必须可用（最常见的回归点）。
- `unbound` 上游绝不能被路由选中（A/B 测试流量在此平台上，选错即断流）。
- 凭据不出现在 GET /admin 响应、错误消息、日志与导出物中。
- 健康探测对死端点（连接拒绝 vs 超时）的收敛速度与退避，不得拖慢转发与启动。
- capabilities 误判（有 GPU 的 linux 端误折叠 GPU 面板 / 无 GPU 端误渲染）——以 `/api/gpu` source 为唯一事实源。

## 协作字段（协议首帖）

- **scope**：A1/A2/B/C/C1（本计划）；**branch**：`docs/018-config-layering`（本 PR，计划先行，实现同分支续提）；**base**：`1206e49`
- **owner（实现主写）**：vince-pc；**Mac 端**：评审 + 双端验收 Mac 侧
- **release-owner**：实现合入后由用户当次指定
- **非目标**：视觉整修（另行立项）、模型池、IF 仓变更、A/B 流量切换（用户自管）

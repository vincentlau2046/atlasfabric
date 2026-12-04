# ③-2 引擎生命周期块（0.1.3）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AF 网关获得自有引擎的全生命周期管理（start/stop/switch/sleep/wake + GPU 状态机 + 运维操作），控制台状态页 uc-engine/uc-gpu/uc-ops 实装；所有权红线：AF 只管理自己启动的进程。

**Architecture:** 新增 `config/engines.json`（CAS，期望态）+ `data/engines-state.json`（运行时账本：PID/启动时刻，实际态）双域；进程管理器 spawn/探活/停止并交叉验证端口归属；GPU 三态从 AF 自有引擎实况派生，VRAM 经 nvidia-smi 尽力读取（缺失即 null，不伪造）；路由在静态 upstreams 之上合并运行中自有引擎；控制台经 typed client 呈现三块。

**Tech Stack:** stdlib-only Python 3.11（ThreadingHTTPServer + subprocess + flock/mutex）、React 19 + TS + TanStack Query（既有栈，零新依赖）。

**Spec:** docs/architecture/atlasfabric-0.1.1-product-delivery.md §7（0.1.3 路线 + 所有权裁定）；IF 语义基线调研报告（2026-12-05，v7.12.47 全部溯源 file:line，核心文件两口径零差异）。

## 裁定记录（Rulings，2026-12-05 实施侧受托裁定）

| # | 裁定 | 理由 | 代价 |
|---|---|---|---|
| R1 | 引擎为**独立 CAS 域** `config/engines.json`（`{revision, engines:{id:{type,models[],port,gpu_role,launch:{argv[],env{}}}}}`）；运行态（pid/健康/睡眠）入 `data/engines-state.json` 非 CAS；路由 = 静态 upstreams ∪ 运行中自有引擎，**同一模型同时出现在 engine 与任一 upstream → 写入时 400 拒绝**（fail-closed，不做静默优先级） | 高频状态变更不得进 CAS；显式性优先 | 若用户想同模型兜底路由需等显式 fallback 语义 |
| R2 | 所有权三分类：`owned`（账本 PID 活 + 端口归属一致）→ 写操作放行；`foreign`（端口被占但主 ≠ 账本）→ 只读观测、写 409 `engine_port_foreign`；`stopped` → 可 start（端口被任何进程占用 → 409）。账本只由 AF spawn 时写入 | AF 缺 IF 没有的「外部持有」分类（IF 只有 DB-idle-但实况忙一种守卫） | 账本丢失时 owned 引擎降级为 foreign（reconcile 可经端口恢复，与 IF「Recovered via fuser」同语义） |
| R3 | GPU 三态只从 **AF 自有引擎**派生（exclusive 在跑→exclusive；仅 shared→shared；无→idle）；三态外**不引入第四态**，外部占用以展示层提示表达（AF idle 但 VRAM 显著占用 → `external_hint`）；VRAM/util 经 `nvidia-smi --query-gpu` 尽力读取，不可用 → null + `unavailable` | 与 console「不伪造 GPU 数值」一致；避免发明 IF 不存在的状态语义 | nvidia-smi 缺失时 GPU 块数值缺失（模式派生不受影响） |
| R4 | 生命周期互斥 = 网关进程内 threading 锁（跨进程由既有 gateway.lock 单写者保证）；切换期间进程内 `switch_target`，同引擎并发操作 409，**「target=idle 永远逃生」原样吸收**；switching 态仅存内存（重启自愈靠 reconcile，单写者架构下可接受） | IF 三层锁中 flock 层已被 gateway.lock 覆盖；持久化 switching_target 对单写者是多余状态 | 网关崩溃于切换中 → 引擎可能残留运行，reconcile 恢复账本（有界风险） |
| R5 | Switch Guard 吸收：切换影响模型 M 时数据面 `/v1/*` 对 M → 503 + `Retry-After: 30`；对切换目标模型放行；手动停止 60s TTL 与 auto-switch toggle **不进 0.1.3**（AF 无 auto-switch，TTL 仅护自动重启） | guard 只服务显式生命周期操作；auto-switch 是独立能力块 | 未来加 auto-switch 时需补 TTL |
| R6 | sleep/wake 吸收**语义与编排**（单睡眠系统互斥、exclusive 睡眠→GPU idle 迁移、wake=停+重部署），仅对声明 `sleep:{enabled:true}` 的引擎类型启用（0.1.3 实现 vLLM 型 hook）；默认引擎无此字段即不可睡 | L2 需引擎启动期注入 flag（IF 同款约束），不能对任意引擎承诺 | 不声明支持即按钮不出现（显式不可用，非静默） |
| R7 | watchdog 不进 0.1.3；健康连续失败 N 次（5）将引擎标 `error`（仅展示）；`/watchdog_status` 等价读数预留不实现 | 重启编排依赖 0.1.3 交付的 start/stop 原语，后续增量低风险；0.1.3 保持诚实范围 | 引擎崩溃需人工重启（状态页可见） |
| R8 | 运维降级：`reconcile` 仅 AF 自有域（孤儿 PID 经端口恢复、死账本清理，输出 actions[]）；`reset` = 停全部自有引擎（优雅→SIGKILL）+ 清账本；**CUDA force-clear / nvidia-smi gpu-reset 不进 0.1.3**（整卡级操作，须显式所有权交接后另裁）；端点命名 `POST /admin/engines/<id>/start|stop|sleep|wake`、`POST /admin/engines/switch {target:<id>|idle}`、`POST /admin/ops/reconcile|reset`；错误封套新增 409 `engine_port_foreign`/`concurrent_switch`、503 `switching` + Retry-After | gpu-clear 在 IF 自己的 dashboard 也无接线（仅 CLI）；整卡清 CUDA 越所有权红线 | 深度清卡场景需 CLI/手动 |

## Global Constraints

- stdlib-only（网关），零新增 npm 依赖（控制台）；Python 3.11；0.1.x patch+1。
- 所有权红线：AF 写操作永不触及账本外进程；nvidia-smi 只读。
- 错误封套对齐 server.py 既有五码风格；新增码见 R8。
- 未声明 sleep 支持的引擎：sleep/wake 端点对该 id 返回 400 `sleep_not_supported`。
- 控制台：密钥不回显（沿用 maskKey）；破坏性操作（stop/switch/reset）显式 confirm；全测试 RED→GREEN。

## Review Focus

- 外部进程占用引擎端口时，每个写端点都必须 409 拒绝且不发送任何信号（kill/terminate 只对账本 PID）。
- 引擎启动失败（spawn 即死 / 端口超时未就绪）必须回滚账本并报告 stderr 摘要，不留半状态。
- switch 中途失败必须尝试回滚旧引擎（IF `_switch_exclusive` 语义），回滚失败如实入结果。
- 数据面 503 guard 只挡受影响模型，不影响其他 upstream 路由。
- engines.json 损坏 → fail-closed 拒启动（与 upstreams.json 同语义）。

## Tasks

### Task 1: 引擎配置域（CAS）+ 校验 + 冲突规则
**Files:** 修改 `packages/product/gateway/atlasfabric_gateway/config.py`（load_engines/_cas_write 复用）、`server.py`（GET/PUT /admin/engines）；测试 `tests/test_engines_config.py`。
- [ ] RED：PUT 合法引擎集 → 200 `{revision}`；缺 launch.argv / 空 models / 非法 gpu_role / 端口越界 → 400 `invalid_config{issues[]}`；expected_revision 不符 → 409。
- [ ] RED：模型与 upstreams 交叠 → 400 `model_conflict`（R1）。
- [ ] GREEN 实现；engines.json 损坏拒启动。

### Task 2: 进程管理器 + 所有权账本
**Files:** 新建 `atlasfabric_gateway/engines.py`（spawn/port 探测/优雅停→SIGKILL/账本读写/所有权三分类/reconcile）；`data/engines-state.json`；测试 `tests/test_engine_manager.py`（stub 引擎脚本：可受控启停的 stdlib http.server）。
- [ ] RED：start → 账本写入 pid、端口就绪后 healthy；stop → 优雅退出、账本清除、端口释放验证。
- [ ] RED：端口被外部进程占 → start 409 `engine_port_foreign`；foreign 引擎写操作全 409 且**零信号发送**（探针断言无 kill）。
- [ ] RED：spawn 即死 → 账本回滚 + stderr 摘要；reconcile 恢复孤儿（账本在、状态失）与清理死账本。

### Task 3: 生命周期端点 + 互斥 + Switch Guard
**Files:** `server.py` + 新 `lifecycle.py`（互斥锁、switch_target、503 guard 挂推理路径）；测试 `tests/test_lifecycle.py`。
- [ ] RED：start/stop/sleep/wake/switch(idle) 端点契约；同引擎并发 → 409；switch 进行中其他引擎操作 409；target=idle 永远放行。
- [ ] RED：切换期间受影响模型数据面 503 + Retry-After: 30，目标模型放行，其他 upstream 路由不受扰。
- [ ] RED：exclusive switch = 停旧→起新→失败回滚旧（结果如实）。
- [ ] sleep：未声明支持 → 400；声明支持且第二引擎欲睡 → 409 单睡眠互斥；exclusive 睡眠 → GPU 派生转 idle。

### Task 4: GPU 状态派生 + VRAM 尽力读取 + 状态视图
**Files:** `engines.py` 扩展（derive_gpu_mode + nvidia-smi 子进程封装）；`GET /api/engines`、`GET /api/gpu`；测试 `tests/test_gpu_view.py`。
- [ ] RED：0/exclusive/shared 派生；nvidia-smi 缺失 → `{vram: null, source:"unavailable"}`；idle+VRAM 高 → `external_hint:true`。
- [ ] 状态视图含：每引擎 id/type/models/port/state/gpu_role/owned 分类/sleep_state；`error` 位（连续 5 次健康失败，R7）。

### Task 5: 控制台三块实装 + client 层
**Files:** 新 `src/api/af/engines.ts`（types + fetchEnginesView/fetchGpuView/生命周期动作）；`StatusPage.tsx` 移除 uc-engine/uc-gpu/uc-ops 占位改实卡；测试 colocated。
- [ ] RED：engines client 四态 verdict 沿用 PUT 形；动作按钮状态机（stopped→start；healthy→stop/sleep?；sleeping→wake）；破坏性操作 confirm。
- [ ] RED：GPU 块 mode + VRAM（null → 「不可用」不显示 0）+ external_hint；外部持有引擎只读徽标、按钮禁用。
- [ ] RED：运维卡 reconcile/reset（reset 显式 danger confirm + 降级说明「不含 CUDA 清理」）。
- [ ] 模型目录含引擎模型（来源列 engine/upstream）。

### Task 6: 评审 minors 折入（F2/F4/F7/F8 + 视觉小项）
- [ ] F2 错误体经 apiErrorMessage 呈现；F4 删除确认 + 重复 id 提示；F7 TryCard 网关宕机时误导文案修正；F8 role="alert" + textarea a11y；建设中卡双标题视觉项。
- [ ] 全套测试绿（console + gateway）。

### Task 7: 构建 + e2e + fresh-context 评审
- [ ] build-product.mjs → 0.1.3 tgz；product-e2e.sh 14 步（扩引擎生命周期步：stub 引擎 start/stop/switch/503 guard）。
- [ ] 子代理 fresh-context 评审（SHIP/fix 循环）。

### Task 8: vince-pc 真机签收（GPU 窗口已备）
- [ ] 前探：ollama/llama.cpp/vllm 可用性 → 选真实引擎（优先 ollama daemon 生命周期 + 真实 VRAM 起落）。
- [ ] 签收链：AF start 引擎（GPU VRAM 上升）→ 健康与状态 → 经 AF 路由真实推理 → switch→idle（VRAM 回落）→ restart → sleep/wake（如支持）→ 所有权守卫（外部端口 409）→ reconcile → reset 后 GPU idle。IF 生产树与容器零接触。
- [ ] 证据回填交付文档 v1.1.9。

### Task 9: 0.1.3 发布（publish.yml 同门）
- [ ] CHANGELOG 0.1.3；version bump；构建终版 tgz；Mac e2e；PR 合并；`gh release create v0.1.3`；publish.yml run（本版授权：用户 2026-12-05「包括发布」）；registry 三重复核 + registry 安装冒烟；文档 v1.1.9 回填。

## 既有调研锚点（实施时直接引用，勿重查）

- IF 语义出处：/stop 归一 `stopped`（model_lifecycle.py:546-621）、_switch_exclusive 回滚（:356-424）、sleep 互斥（:683-686）、Switch Guard（handler.py:891-925）、switch 门序（manager.py:398-619）、GPU 派生（gpu_state.py:92-107）、端口探针 fail-visible（platform/probe.py:57-73）。
- AF 现状：server.py 289 行（CAS 五码风格 :1-3、路由表 :90-128）、config.py `_cas_write`:86-98、gateway.lock 单写者、数据根布局 config.py:24-56。
- 控制台：StatusPage 占位块 :44-58、client 层 `api/af/*`、测试 harness `_harness.py`。

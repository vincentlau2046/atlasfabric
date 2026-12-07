# AtlasFabric 0.1.10 引擎交付统一（Docker 发射 + NInfer 包化 + 真实 catalog）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AF 引擎域获得容器发射能力（Docker），NInfer 以包形态进真实 catalog，Mac 现网同型真实包条目补齐——吸收 A06（Docker 门面缺口）与 A12-G1/G2（能力包交付断层）。

**Architecture:** engine spec `launch` 扩为判别式（process argv ｜ docker 形态）；`engines.py` 发射/归属/停止按 runtime 分派，容器账本记 `container_id`，所有权红线不变（只管 AF 自启容器）；packs manifest `runtime` 扩 docker 形态，`build_engine_spec` 桥接注入宿主端口。

**Tech Stack:** 现有 vendored Python 网关（engines.py/packs.py/config.py）；docker CLI 经 subprocess（不引入 SDK 依赖）。

**Spec:** 生产就绪路线图（PR #64，已批准）0.1.10 块；迁移审视 A06/A12 行（`docs/architecture/atlasfabric-0.1.x-completion.md` §1）。

## 全局约束

- 所有权红线（engines.py 头注 R2）：只对「账本记录且归属一致」的自有引擎发信号——容器形态 = 账本 `container_id` 且 `docker inspect` 运行中且名为 `af-<engine_id>`。
- docker 不可用（binary 缺失/daemon 挂）→ `StartFailed`（如引擎缺失），**不拖垮网关**（fail-visible，不吞）。
- 纯新增分支：process 发射路径一字不动；framework 引擎配置路径保留（双路径并存 = IF 现状对齐）。
- 探针 fail-visible 原则不变（ProbeError 不吞）。
- 权重不随包：catalog 条目模型走模型库引用，仓内零权重文件；零实例配置规则照 A3（端点/镜像名如实但不含凭据）。
- 单测不依赖真 docker（mock docker CLI 子进程）；真 docker 验收走隔离脚本。
- 版本 0.1.10，patch 序列；合入序在 0.1.8（PR #62）、0.1.9 之后，开工基点 1206e49、合入前重核主线。

## Review Focus

- **容器归属判定的竞态**：classify 与 start 就绪窗之间容器被换——inspect 名字必须匹配 `af-<engine_id>` 账本值，不能只看端口在听。
- **stop 的容器形态**：绝不能走 `_kill_process_group`（容器内 pid 非宿主 pid）；必须 `docker stop`，grace 语义对齐进程形态（10s→强杀）。
- **docker CLI 失败面**：`docker run` 部分成功（容器建了但启动失败）也必须回滚清账本；inspect/stop 的非零退出要带 stderr 进错误（fail-visible）。
- **manifest 严格性回归**：docker 形态新增字段必须进 `_RUNTIME_ALLOWED` 白名单并双向互斥校验（generic 带 docker 字段 / docker 带 launch_argv 均拒绝）。
- **catalog 条目可安装性**：真实条目的 disk_mb/parameter_count_b 必须通过 `admit()` 与策略默认值，别造一个永远 422 的目录。

## 任务分解

### Task 1: engine spec 容器形态（config.py 校验）

**Files:** Modify `packages/product/gateway/atlasfabric_gateway/config.py`（`read_engines` 校验路径）；Test `packages/product/gateway/tests/test_engines_config.py`
（执行修正 2026-12-07：校验真实落点 = `server.py _validate_engines`——`read_engines` 无校验，见 SDD ledger Ruling。）

**Interfaces（Produces）:** spec.launch 判别式——
`{"argv": [...]}`（现状，不动）｜`{"runtime": "docker", "image": str非空, "container_port": int 1-65535, "args"?: [str], "volumes"?: [{"host": str, "container": str}], "env"?: {str: str}, "docker_args"?: [str]}`。两形态互斥；未知键拒绝（沿 config 既有校验风格）。

- [x] 失败测试：docker 形态缺 image / container_port 越界 / 与 argv 混用 / 未知键 → 校验错误（4 例；实落 9 例——补 布尔/volumes/env/runtime 值/process 未知键）
- [x] 通过测试：合法 docker spec 读回字段完整（1 例）
- [x] 实现 + 全套 `test_engines_config.py` 绿 → commit（全套网关 391 passed）

### Task 2: Docker 发射器（engines.py 分派）

**Files:** Modify `engines.py`（`EngineManager.start/stop/classify` 分派 + 新 `_Docker` 内部助手）；Test `test_engine_manager.py`

**Interfaces（Produces）:**
- 账本容器条目：`{"container_id": str, "runtime": "docker", "port": int, "started_at": iso}`（进程条目不变）
- `docker run -d --name af-<engine_id> -p {spec.port}:{container_port} [--volume h:c ...] [-e k=v ...] [docker_args...] {image} [args...]` → stdout 首行 = container_id
- classify(docker) = owned(账本 container_id + inspect Running + 名匹配) / foreign(端口被占无账本) / stopped
- stop(docker) = `docker stop -t 10` → 清账本；失败带 stderr 抛 EngineOpError(http=502)

- [x] 失败测试（mock docker CLI）：docker spec start 调用 docker run 且账本记 container_id；docker 缺失 → StartFailed 不拖垮；stop 走 docker stop 不走 killpg；classify 三态；名字不匹配判 foreign；run 部分失败回滚清账本（7 例：含 run rc≠0 stderr 透出、重复 start 409）
- [x] 实现分派 + `_DockerLauncher` 助手；进程路径回归测试全绿（15/15）
- [x] 全套网关绿 → commit（398 passed）

### Task 3: manifest runtime docker 形态（packs.py）

**Files:** Modify `packs.py`（`_RUNTIME_ALLOWED`、`validate_manifest`、`build_engine_spec`）；Test `test_packs.py`

**Interfaces（Produces）:** `runtime.engine == "docker"` ⇔ `image`+`container_port` 必填、`launch_argv` 禁止、`args/volumes/env/docker_args` 可选；`engine == "generic"` ⇔ `launch_argv` 必填、docker 字段禁止。`build_engine_spec` docker manifest → Task 1 的 docker launch spec（`{port}` 宿主端口注入 `-p` 映射）。

- [x] 失败测试：docker manifest 缺 image / container_port 越界/布尔/字符串 / volume 条目缺 container / generic 混入 docker 字段 / docker 带 launch_argv（6 例校验）+ build_engine_spec 产出 docker launch 且 {port} 注入 args（1 例）
- [x] 实现（_RUNTIME_DOCKER_ALLOWED 白名单 + validate_manifest docker 分支 + build_engine_spec argv 可选化；worker 按 engine 分派）→ 全套网关 405 passed → commit

### Task 4: catalog 真实条目（NInfer 包化 + Mac 现网同型）

**Files:** Modify `packs_catalog.json`；Test `test_packs.py`（catalog 加载校验）

**Interfaces（Produces）:** 新条目——
- `llm.ninfer-35b`（runtime docker，`image` 用 IF 现网 NInfer 镜像名——真机签收窗口在 vince-pc 只读核对后钉死；gpu_role `exclusive`，disk_mb 按现网实际）
- `llm.qwen3-4b-instruct-2507@1.0.0`、`embedding.bge-m3@1.0.0`（对齐 Mac 现网已装包；模型 id 引用模型库，**仓内零权重**；runtime generic）
- [x] 测试：load_catalog 全条目（4 条）过 validate_manifest + admit(默认策略)（2 例）+ 发射器 ~ 路径展开（1 例，catalog 零实例配置 ⇔ docker -v 需绝对路径的配套）
- [x] 落条目 → 绿 → commit（现网只读核查：NInfer 镜像 ninfer:master/容器内 8080/ninfer-serve 参数序/权重实测 21734MiB→disk_mb 21800，来源 IF models.d/qwen36-35b-ninfer.yaml + process_manager/ninfer.py + vince-pc 权重 stat；llama 两包对齐 ~/.inferfabric/packs 已装包 manifest 与现网运行配置）

### Task 5: 隔离 docker 验收脚本 + e2e 扩展

**Files:** Create `scripts/acceptance/docker-engine.sh`；Modify `scripts/acceptance/product-e2e.sh`；Test 随脚本

- [x] stub 容器引擎全生命周期脚本 `scripts/acceptance/docker-engine.sh`（start→healthy→路由 200→stop→账本清空→端口释放→容器移除）；docker/daemon 缺失时 SKIP 并如实标注（不伪造 PASS）——Mac 实跑 SKIP 留痕（本机无 docker）
- [x] e2e 链补 docker 引擎步骤（step 26：同款全生命周期断言 + docker 缺失 SKIP 分支；spec JSON 生成器与载荷已本地验证）
- [x] 双端跑通：Mac 侧 SKIP 留痕 + 单测全绿 → commit；vince-pc 主跑 PASS 证据回填本 PR（其隔离 docker 验收主跑职责）

### 真机签收（独立授权点，不在本 PR 合入门内）

- NInfer 包 install→start→路由→stop 全链在 vince-pc GPU 实机执行；须用户开放 GPU 窗口授权；证据（镜像名、启动日志摘要、路由 200、停止后端口释放）回填本 PR。合入门 = Task 1-5 全绿 + 双端证据；真机签收随后补录。

## 协作字段

- **scope**：Task 1-5 + 真机签收补录；**branch**：`feat/010-engine-delivery`；**base**：`1206e49`（合入前重核主线，需先合 0.1.8/0.1.9）
- **owner（实现主写）**：Mac；**vince-pc**：隔离 docker 验收主跑 + NInfer 真机签收
- **发布**：0.1.10 发布无需当次授权（发布链纪律自动执行）；升级两端生产实例须审批（授权边界修正 2026-12-07）

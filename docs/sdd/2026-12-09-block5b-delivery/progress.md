# SDD ledger — plan: 块5b 交付路径（0.1.17；接块5 ledger Rulings B5-1..13）

设计状态：**草案 v1（2026-12-09，vince-pc 执笔；含用户平台分化域修正 B5-14；待 Mac 评审定稿）**｜
范围：A06（Docker 发射/依赖分层）+ A12（真实 catalog/NInfer 包化/原地引用）；Mac 包形态结构表达不实施（M1）｜
回退动作：patch 位回退（容器形态为引擎域增量校验，进程路径一字不动）。

## 一、用户域修正（最高优先级输入）

**Ruling B5-14（平台分化——用户 2026-12-09 明示）**:
- **Mac 端不支持 NInfer**。NInfer = vince-pc/Linux 交付路径（Docker）。
- **能力包在两个平台不一样**：catalog 条目必须声明平台适用性；安装按平台门禁
  fail-visible（不适用拒装，不静默装坏）。
- 需求层次：AF 单轨桥（manifest→engines.json→生命周期）不变；**发射器按 runtime
  类型分派**——`process`（既有 argv 路径，零改动）/ `docker`（5b 新增，Linux）；
  Mac 现网包形态（llm.qwen3-4b / embedding.bge-m3，IF `<id>/<ver>/{manifest,models/,runtime/}`）
  作为 catalog/manifest **结构表达**纳入（平台=darwin，runtime 类型按 IF 形态记录），
  其**实装与验收归 M1 窗口**（embedding 是否纳入届时定案，B5-3 不变）。

## 二、设计

### 1. 引擎 spec 容器形态（config 校验，T1）
`type: "docker"` 新形态：`{type:"docker", image:<str>, port:<int>, gpu_role, models,
volumes:[{host,container,readonly?}], env?}`。校验：image/port/models 必填；
volumes 条目 host/container 非空、host 必须绝对路径（原地模型引用）；`launch` 与
`type:"docker"` 互斥（同现 400）。进程形态（type vllm/…+launch）校验零改动。

### 2. Docker 发射器（engines.py，T2）
- 发射：`docker run -d --name af-<engine_id> -p <port>:<port> [-v host:container[:ro]]
  [-e K=V] <image> <cmd?>`；账本记 `container_id`（`store` 引擎条目扩展）。
- 归属（classify 扩展）：docker 形态 → `docker inspect` 按容器名查状态（running →
  owned；名存非 running → stopped+清理；端口被非 AF 容器/进程占 → foreign）。
  红线不变：只处置 AF 自有容器。
- 就绪门禁：复用 _wait_ready（端口映射后同语义）+ probe_health 三态。
- stop：`docker stop`（grace）→ `docker rm`；账本收敛。
- **docker 不可用 fail-visible**：start 报错带原因（`docker_unavailable`），
  网关其余功能不拖垮（错误即管理面 502 形态，无重试风暴）。
- 权限/守护假设：docker CLI 在 PATH；socket 权限错误如实透出。

### 3. catalog 平台分化 + 真实条目（T3）
- catalog 条目增 `platforms: ["linux"|"darwin"]`（缺省=不限）；安装门禁：宿主平台
  不在条目 platforms → 拒装 fail-visible。
- 新条目：`llm.ninfer`（platforms:["linux"]，runtime.type="docker"，NInfer 镜像，
  models 原地引用）+ `llm.stub-docker`（platforms:["linux"]，演示/验收用合成镜像形，
  实跑用本机已镜像或 SKIP）。
- **Mac 同型 llm 条目（结构表达）**：`llm.<合成名>`（platforms:["darwin"]，
  runtime 按 IF `<ver>/runtime/` 形态记录，不实施发射——安装门禁在 Linux 上拒之、
  在 darwin 上装到「结构就绪」即止，实发归 M1）。
- 脱敏：catalog 公开仓条目一律合成占位名；真名随安装实例注入。

### 4. 原地模型引用（T4）
- manifest `models/` → volumes host 路径（**只读挂载**，不复制权重）。
- 安装校验：引用路径在场（不存在 fail-closed 带 cause）；路径不随卸载删除。

### 5. 探活/停止/清理（T2 一并）
- probe_health 复用（映射端口）；卸载 = 容器停+rm + 声明摘除 + 模型引用不动；
  孤儿容器（网关重启后 container_id 在账、容器在跑）→ reconcile 识别 owned 收敛。

### 6. 验收（T5）
- 隔离 docker 验收脚本（vince-pc 主跑）：docker 缺失 → SKIP 如实标注；
  单测 mock docker CLI（不依赖真 docker）——`#65` 同配方。
- e2e 步 32：docker 在场环境验安装→桥写 spec→start→数据面命中→stop→卸载；
  docker 缺失环境 SKIP。
- NInfer 真机签收归 L1（用户窗口 + Mac 协调）。

## 三、Rulings（草案期）

- B5-14：平台分化（用户明示）——NInfer 仅 Linux；Mac 不支持 NInfer；catalog 平台
  门禁；Mac 包形态结构表达不实施（M1）。
- B5-15：docker 不可用 fail-visible（不重试、不拖垮网关；错误形态与管理面 502 同族）。
- B5-16：进程路径零改动（`type+launch` 既有校验与发射一字不动；docker 为平行新形态，
  双路径并存 = #65 计划要点沿袭）。
- B5-17：权重永不随包/永不删除——volumes 只读 + 卸载不动引用。

## 任务分解（TDD）

- [ ] T1 容器形态校验（RED：互斥/必填/volumes 约束）
- [ ] T2 Docker 发射器（mock docker CLI：发射/归属/stop/fail-visible；真 docker 走隔离脚本）
- [ ] T3 catalog 平台门禁 + 新条目（RED：平台不符拒装）
- [ ] T4 原地引用校验（RED：路径缺失拒装；卸载不动模型）
- [ ] T5 隔离 docker 验收脚本 + e2e 步 32 + 版本位 0.1.17 三镜像 + 双 CHANGELOG

## 评审收编（Mac @5b133ae，2026-12-09；挂起前入稿）

- **F-1（重要）**：「桥不变」改口径——**接口不变，解析/spec 生成按 runtime 类型分派**：
  `_RUNTIME_ALLOWED` 放行 docker 字段、`launch_argv` 条件必填、install worker 按类型取
  image/argv、`build_engine_spec` 出两形态（四项列 T3 必做）。
- **F-2（重要）**：`_validate_engines` 现无条件要求 launch.argv——改**按类型条件必填**
  （type==docker 校验 image/port/volumes，否则校验 launch）；T1 增 RED「docker spec
  无 launch 可写入、进程 spec 无 launch 仍 400」。
- **F-3（重要）**：发射串补 **GPU 映射**——`gpu_role != none` → `--gpus`（具体 all/
  device=N 定稿时裁）；T2 增断言「exclusive 含 GPU 参数 / none 不含」（防管理面绿、
  数据面错的占用未知镜像问题）。
- F-4+（记录）：平台门禁落点与 platforms 声明位置定稿时写死；全文见 PR #90 评审帖。

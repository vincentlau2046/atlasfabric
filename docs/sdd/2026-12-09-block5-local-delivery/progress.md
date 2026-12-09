# SDD ledger — plan: docs/architecture/atlasfabric-0.1.x-completion.md（块5 本地模型部署与生命周期）

设计状态：**草案 v1（2026-12-09，vince-pc 执笔审视；待 Mac fresh-context 评审后定稿）**｜
裁决日期与范围：块5 全部（A06/A08/A12 + B6；5a=0.1.16、5b=0.1.17 按合入序）｜
负责端：本审视 vince-pc 执笔；实现 owner 以认领板为准｜
回退动作：patch 位回退（引擎/包域为既有域增量，不动数据面路由契约）。

## 一、迁移审视（migration-review §3 对照 A06/A08/A12/B6）

| 项 | 证据基线（现网/代码取证） | 处置 | 用户价值 | 必验项 |
|---|---|---|---|---|
| A06 · P0 运行时分发 | AF 侧 `engines.py` 仅 subprocess Popen；Docker 发射缺位；IF 门面静态接线缺口（facade 未转发 docker 分支）为 IF 侧教训，AF 单轨桥不受其影响 | **5b 纳入**：Docker 发射器（账本 container_id、docker 不可用 fail-visible 不拖垮网关）+ 依赖分层（控制面必备/引擎可选按 OS 分册，随包 manifest runtime 形态） | npm 用户装完即可交付容器引擎；不依赖开发机 _deps | 隔离 docker 验收脚本（缺 docker SKIP 如实标注）；Docker/非 Docker 分支真适配器+真门面各验 |
| A08 · P0 网关接管 | AF 已有：互斥 switch（全锁就绪等待）、classify 三态、switch_guard（Retry-After）、E7 pack_uninstalling 窗口、probe_health 三态 | **5a 纳入（stub 钉死）**：验收矩阵补齐——已登记但已死、加载占卡未就绪、对账恢复、占用未知不当空闲、CLI/HTTP 并发切换只启动一次（HTTP 已验，并发语义再钉）；**配置变更不自动重启**语义显式化（配置 PUT 不触发引擎重启，重启只走显式 start/switch） | 生命周期异常路径可恢复、可观测 | 隔离 stub 全矩阵；真机证据归 L1/L2 不在本块 |
| A12 · P1 包交付断层 | AF packs_catalog 仅 stub-echo；IF 现网双包（llm.qwen3-4b/embedding.bge-m3）`<id>/<ver>/{manifest.yaml,models/,runtime/}` 形态已取证；AF 单轨桥（manifest→engines.json→生命周期）已定为统一入口且 ④ 导入域已收已装包清单 | **5b 纳入**：真实 catalog（NInfer 包化 + Mac 现网同型 llm 条目；**权重不随包**——`models/` 原地引用只读模型库）；vllm/sglang/asr/tts 包化**延期 0.2.0**（A12 原处置不变）；embedding 是否入 catalog 随 M1 预算定案（M1 未定案前 catalog 先 llm 型） | Mac 现网交付形态在 AF 等价可用；两端在用能力均有交付路径 | 安装→桥写 engines.json→start→数据面命中包模型→停止→卸载全链；原地引用不复制权重 |
| B6（快照基线引擎快启/健康语义） | IF 引擎快启语义与健康三态已部分吸收（probe_health 三态、_wait_ready 门禁） | **5a 收口**：就绪门禁语义钉死——「进程已起 ≠ 模型就绪」三分（unreachable/starting/healthy）作为 start/switch/池 local 候选的统一判定源（T5 步骤4 已接 mgr 运行态）；补 healthy 判定对 `/v1/models` 200 的探活缓存/抖动语义 | 生命周期判定单一事实源，无双判 | stub 三态注入用例（端口在 HTTP 未就绪 / 端口不在 / 健康） |

**不复活声明**：#65（0.1.10 引擎交付统一计划）已关未合——其 Task 清单作为 5b 的**范围参照**（容器形态校验、Docker 发射器、manifest runtime docker 形态、真实 catalog、隔离验收），实现一律从当前 main 重落；其分支/账本不续用。

## 二、5a 设计（0.1.16：stub 生命周期硬化）

**范围**：不动交付路径（5b），只以隔离 stub 把生命周期异常路径钉死。全部用例走 `tests/_stub_engine.py` 与既有 `_harness`（无 GPU、无 docker）。

1. **回滚矩阵（switch/start 失败路径）**：
   - switch 目标 start 失败（stub hang 超时）→ 自动回滚旧引擎（既有 rollback 列表）→ 断言：旧引擎 owned、新引擎 stopped、GPU 模式回 exclusive（旧目标）、switch_target 清空、异常账本一条；
   - switch 就绪后归属抢注（M2 路径）→ 回滚 + 409 形态；
   - start 失败（ready_timeout）→ 账本无残留 owned 行、store 清理。
2. **就绪门禁三态**：stub `--mode hang/healthy/dead` 注入三态；`probe_health`、`/api/engines` 视图、池 local 候选 dry-run 判定三方一致（同一 classify 源）。
3. **卸包恢复**：uninstall 在途（stage=removing）时数据面 503 pack_uninstalling（E7 已有，钉回归）；uninstall 中断（进程重启模拟）→ reconcile 把孤儿账本收敛到真实态（installed/removed 判定以引擎进程与 catalog 在册为准）；failed 行重装即恢复（:133 语义钉死）。
4. **配置变更不自动重启**：PUT /admin/engines 改声明（模型名/port）→ 已 owned 引擎**不**重启、数据面按旧进程实发直至显式 stop/start；新增诊断事件（config info 级）标注「声明与运行态漂移」。语义与 A08「不要因端口不同就认为能共管」对齐。
5. **e2e**：product-e2e 步 31（stub 异常注入：switch 失败回滚/卸包恢复/声明漂移），既有步 11-14 不动。

**非目标**：Docker 发射、真实 catalog、NInfer 包化（5b）；真实权重加载（L1/L2 签收）；池域改动（块4 已收）。

## 三、5b 设计（0.1.17：交付路径补齐，范围级——5a 落地后细化定稿）

1. **Docker 发射器**：engine spec 容器形态（config 校验：image/volume→原地模型库只读挂载/port 映射）；
   发射走 docker CLI（subprocess），账本记 container_id；所有权红线不变（classify 扩展 container 归属）；
   docker 不可用 → fail-visible（start 报错带原因），网关其余功能不拖垮。
2. **真实 catalog**：`packs_catalog.json` 增 NInfer 包化条目 + Mac 现网同型 llm 条目（**合成占位**——公开仓 fixture 不夹带真实模型名/价格，真名随安装实例注入）；manifest runtime docker 形态；安装→桥写 engines.json→既有生命周期（单轨桥不变）。
3. **原地模型引用**：manifest `models/` 引用只读模型库路径（不复制权重）；安装校验引用在场（缺失 fail-closed 带 cause）。
4. **探活/停止/清理**：容器探活复用 probe_health（端口映射后同语义）；stop = docker stop + 账本收敛；卸载 = 容器停止 + 条目摘除 + 引用不动（模型库永不删除）。
5. **验收**：隔离 docker 验收脚本（vince-pc 主跑；无 docker SKIP 如实标注）+ e2e 扩展（docker 缺失环境 SKIP）；NInfer 真机签收归 L1 窗口（用户当次授权）。

## 四、Rulings（草案期）

- Ruling B5-1（分版）: 5a=0.1.16、5b=0.1.17（按合入序；5b 定稿在其前块的回归绿后另行评审）。
- Ruling B5-2（不复活线）: #65 仅作范围参照；分支 feat/010-engine-delivery 与其账本不续用、不 cherry-pick——5b 从 main 重落并由本轮评审背书。
- Ruling B5-3（真机边界）: 5a/5b 全部验收以隔离 stub/docker 脚本为限；真实权重加载、指定模型推理、显存归还归 L1/L2/M1 窗口（用户当次授权 + 双端协调），本块不含。
- Ruling B5-4（配置漂移语义）: 配置变更不自动重启为**产品语义**而非缺陷——生命周期操作与配置写分离；漂移以诊断事件可见（A08「不要为 npm 启动器另写调度」的对齐项）。

## 任务分解（5a，TDD）

- [ ] T1 回滚矩阵 stub 用例（RED 3 例：switch 失败回滚/抢注回滚/start 失败清理）
- [ ] T2 就绪门禁三态一致性（probe/视图/池 dry-run 同源断言）
- [ ] T3 卸包恢复（removing 窗口回归 + 中断收敛 + failed 重装）
- [ ] T4 配置漂移语义（PUT 不重启 + 诊断事件）
- [ ] T5 e2e 步 31 + 版本位 0.1.16 三镜像 + 双 CHANGELOG

（任务实施随认领板走；5b 细化定稿在 5a 合入后。）

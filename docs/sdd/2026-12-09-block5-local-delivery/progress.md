# SDD ledger — plan: docs/architecture/atlasfabric-0.1.x-completion.md（块5 本地模型部署与生命周期）

设计状态：**定稿 v2（2026-12-09——Mac 评审 F-2..F-6 采纳修文、F-1 驳回附证据；处置表落 PR #87）**｜
裁决日期与范围：块5 全部（A06/A08/A12 + B6；5a=0.1.16、5b=0.1.17 按合入序）｜
负责端：本审视 vince-pc 执笔；实现 owner 以认领板为准｜
回退动作：patch 位回退（引擎/包域为既有域增量，不动数据面路由契约）。

## 一、迁移审视（migration-review §3 规则，行锚 = docs/architecture/migration-baseline.md：A06:26 / A08:28 / A12:32；B6 = 本路线图内块5行）

| 项 | 证据基线（现网/代码取证） | 处置 | 用户价值 | 必验项 |
|---|---|---|---|---|
| A06 · P0 运行时分发（baseline:26） | AF 侧 `engines.py` 仅 subprocess Popen；Docker 发射缺位；IF 门面静态接线缺口（facade 未转发 docker 分支）为 IF 侧教训，AF 单轨桥不受其影响 | **5b 纳入**：Docker 发射器（账本 container_id、docker 不可用 fail-visible 不拖垮网关）+ 依赖分层（控制面必备/引擎可选按 OS 分册，随包 manifest runtime 形态） | npm 用户装完即可交付容器引擎；不依赖开发机 _deps | 隔离 docker 验收脚本（缺 docker SKIP 如实标注）；Docker/非 Docker 分支真适配器+真门面各验 |
| A08 · P0 网关接管（baseline:28） | AF 已有：互斥 switch（全锁就绪等待）、classify 三态、switch_guard（Retry-After）、E7 pack_uninstalling 窗口、probe_health 三态 | **5a 纳入（stub 钉死）**：验收矩阵补齐——已登记但已死、加载占卡未就绪、对账恢复、占用未知不当空闲、CLI/HTTP 并发切换只启动一次（HTTP 已验，并发语义再钉）；**配置变更不自动重启**语义显式化（配置 PUT 不触发引擎重启，重启只走显式 start/switch） | 生命周期异常路径可恢复、可观测 | 隔离 stub 全矩阵；真机证据归 L1/L2 不在本块 |
| A12 · P1 包交付断层（baseline:32） | AF packs_catalog 仅 stub-echo；IF 现网双包（llm.qwen3-4b/embedding.bge-m3）`<id>/<ver>/{manifest.yaml,models/,runtime/}` 形态已取证；AF 单轨桥（manifest→engines.json→生命周期）已定为统一入口且 ④ 导入域已收已装包清单 | **5b 纳入**：真实 catalog（NInfer 包化 + Mac 现网同型 llm 条目；**权重不随包**——`models/` 原地引用只读模型库）；vllm/sglang/asr/tts 包化**延期 0.2.0**（A12 原处置不变）；embedding 是否入 catalog 随 M1 预算定案（M1 未定案前 catalog 先 llm 型） | Mac 现网交付形态在 AF 等价可用；两端在用能力均有交付路径 | 安装→桥写 engines.json→start→数据面命中包模型→停止→卸载全链；原地引用不复制权重 |
| B6（快照基线引擎快启/健康语义；completion doc 块5行:82） | IF 引擎快启语义与健康三态已部分吸收（probe_health 三态、_wait_ready 门禁） | **5a 收口**：就绪门禁语义钉死——「进程已起 ≠ 模型就绪」三分（unreachable/starting/healthy）作为 start/switch/池 local 候选的统一判定源（T5 步骤4 已接 mgr 运行态）；补 healthy 判定对 `/v1/models` 200 的探活缓存/抖动语义 | 生命周期判定单一事实源，无双判 | stub 三态注入用例（端口在 HTTP 未就绪 / 端口不在 / 健康） |

**不复活声明**：#65（0.1.10 引擎交付统一计划）已关未合——其 Task 清单作为 5b 的**范围参照**（容器形态校验、Docker 发射器、manifest runtime docker 形态、真实 catalog、隔离验收），实现一律从当前 main 重落；其分支/账本不续用。

## 二、5a 设计（0.1.16：stub 生命周期硬化）

**范围**：不动交付路径（5b），只以隔离 stub 把生命周期异常路径钉死。全部用例走 `tests/_stub_engine.py` 与既有 `_harness`（无 GPU、无 docker）。

1. **回滚矩阵（switch/start 失败路径）**：
   - switch 目标 start 失败（stub hang 超时）→ 自动回滚旧引擎（既有 rollback 列表）→ 断言：旧引擎 owned、新引擎 stopped、GPU 模式回 exclusive（旧目标）、switch_target 清空、异常账本一条；
   - switch 就绪后归属抢注（M2 路径）→ 回滚 + 409 形态；
   - start 失败（ready_timeout）→ 账本无残留 owned 行、store 清理。
2. **就绪门禁三态**：`tests/_stub_engine.py`（位置参数 `<port> <mode>`，无旗标）注入三态——`unreachable=hang`（永不监听）/`starting=slowbind`（1.5s 后 bind）/`healthy=healthy`（无 `dead` 态，立即退出为 `die`）；`probe_health` 与 `/api/engines` 视图两方同源断言（同一 classify 源）。
3. **卸包恢复**：uninstall 在途（stage=removing）时数据面 503 pack_uninstalling（E7 已有，钉回归）；uninstall 中断（进程重启模拟）→ reconcile 把孤儿账本收敛到真实态（installed/removed 判定以引擎进程与 catalog 在册为准）；failed 行重装即恢复（:133 语义钉死）。
4. **配置变更不自动重启**：PUT /admin/engines 改声明（模型名/port）→ 已 owned 引擎**不**重启、数据面按旧进程实发直至显式 stop/start；新增诊断事件（config info 级）标注「声明与运行态漂移」。语义与 A08「不要因端口不同就认为能共管」对齐。
5. **e2e**：product-e2e 步 31（stub 异常注入：switch 失败回滚/卸包恢复/声明漂移），既有步 11-14（11 配置+启停 / 12 推理路由+停止503 / 13 switch+Guard / 14 foreign+ops，product-e2e.sh 在案）不动。

**非目标**：Docker 发射、真实 catalog、NInfer 包化（5b）；真实权重加载（L1/L2 签收）；池域改动（块4 已收——就绪三态不入 build_runtime_view，留块6 受控增量）。

## 三、5b 设计（0.1.17：交付路径补齐，范围级——5a 落地后细化定稿）

1. **Docker 发射器**：engine spec 容器形态（config 校验：image/volume→原地模型库只读挂载/port 映射）；
   发射走 docker CLI（subprocess），账本记 container_id；所有权红线不变（classify 扩展 container 归属）；
   docker 不可用 → fail-visible（start 报错带原因），网关其余功能不拖垮。
2. **真实 catalog**（F-5 定稿澄清：NInfer 走 packs-catalog 自有 manifest 桥——不新增 deploy_wizard 引擎 id，与 builtin llm.stub-echo 同型）：`packs_catalog.json` 增 NInfer 包化条目 + Mac 现网同型 llm 条目（**合成占位**——公开仓 fixture 不夹带真实模型名/价格，真名随安装实例注入）；manifest runtime docker 形态；安装→桥写 engines.json→既有生命周期（单轨桥不变）。
3. **原地模型引用**：manifest `models/` 引用只读模型库路径（不复制权重）；安装校验引用在场（缺失 fail-closed 带 cause）。
4. **探活/停止/清理**：容器探活复用 probe_health（端口映射后同语义）；stop = docker stop + 账本收敛；卸载 = 容器停止 + 条目摘除 + 引用不动（模型库永不删除）。
5. **验收**：隔离 docker 验收脚本（vince-pc 主跑；无 docker SKIP 如实标注）+ e2e 扩展（docker 缺失环境 SKIP）；NInfer 真机签收归 L1 窗口（用户当次授权）。

## 四、Rulings（草案期）

- Ruling B5-1（分版）: 5a=0.1.16、5b=0.1.17（按合入序；5b 定稿在其前块的回归绿后另行评审）。
- Ruling B5-2（不复活线）: #65 仅作范围参照；分支 feat/010-engine-delivery 与其账本不续用、不 cherry-pick——5b 从 main 重落并由本轮评审背书。
- Ruling B5-3（真机边界）: 5a/5b 全部验收以隔离 stub/docker 脚本为限；真实权重加载、指定模型推理、显存归还归 L1/L2/M1 窗口（用户当次授权 + 双端协调），本块不含。
- Ruling B5-4（配置漂移语义）: 配置变更不自动重启为**产品语义**而非缺陷——生命周期操作与配置写分离；漂移以诊断事件可见（A08「不要为 npm 启动器另写调度」的对齐项）。

## Rulings（定稿期）

- Ruling B5-5（F-1 驳回附证据）: 路线图文件 `docs/architecture/atlasfabric-0.1.x-completion.md` 在 main 在案
  （`git cat-file -e 8ff3197:<path>` 通过；历史 6026a3a/8396ee0）。Mac 评审 F-1 的「文件不存在」为
  评审作业检视路径误差，请其复核；ledger 身份行维持指向。
- Ruling B5-6（F-2 采纳）: 审视表溯源锚修正为 migration-baseline.md 行锚（:26/:28/:32）——
  原文误写 migration-review §3，属引用文件名错误非内容错误。
- Ruling B5-7（F-3 采纳）: stub 契约按 tests/_stub_engine.py 实义修正（位置参数；unreachable=hang /
  starting=slowbind / healthy=healthy；无 dead）。T2 收缩为两方同源（F-4 采纳）——池域三态呈现
  留块6 受控增量，不越「块4 已收」非目标。
- Ruling B5-8（F-5/F-6 澄清）: NInfer 走 packs-catalog manifest 桥不新增引擎 id（5b 定稿细化）；
  e2e 步 12/13/14 在 product-e2e.sh 在案（Mac banner 检索形态漏检，附步名）。

## Rulings（5a 实施期）

- Ruling B5-9（e2e 残留卫生）: 成功轮 31c 残留 owned 引擎（trap 不含 stub-engine）会令
  **下一轮**步 11 后的 start 桩绑口失败 502（PUT 不校验端口占用——探针实证 200）。
  三重修复：31c 收尾停 e1（消残留源）+ trap 增 stub-engine 清理 + 步 11 预清。
  教训：pkill 模式在 wrapper 命令行携带同字面量时会自杀（exit 144 ×3）——e2e 脚本
  内清理必须独立执行，不在携带 pkill 文本的复合命令里跑。
- Ruling B5-10（钉性质）: T1/T2 六例即刻全绿——既有机械正确，性质为回归钉
  （characterization）非 RED；5a 的 RED 面在 T3 孤儿收敛与 T4 漂移事件（新增行为）。
- Ruling B5-11（31c 断言口径）: 漂移事件含中文——e2e 原文 grep 会被 JSON 转义
  （ensure_ascii）糊掉，改 node 解析式断言（category=config ∧ message 含「漂移」）。

## 5a 交付记录（2026-12-09）

- [x] T1 回归钉 3 例（switch 失败回滚/foreign 短路/start 无残留）——即刻绿
- [x] T2 回归钉 3 例（healthy/unreachable/slowbind 两方同源）——即刻绿
- [x] T3 RED→GREEN 4 例（E7 窗口钉 / failed 重装钉 / **孤儿 removing reconcile
  收敛 removed** / **改声明收敛 failed 保留现场**——converge_orphan_uninstalls）
- [x] T4 RED→GREEN 2 例（PUT 不重启 pid 钉 / **漂移诊断事件**——PUT engines
  对 owned 引擎声明变更发 config info）
- [x] T5 e2e 步 31（31a/31b/31c）+ trap/预清卫生 + 版本位 0.1.16 三镜像 +
  双 CHANGELOG；gateway **736+10 绿**；product-e2e **双连跑 47 步 exit 0**
  （tgz 84de4203…d9dd）

## Rulings（评审处置批）

- Ruling B5-12（F-1 采纳）: T4 漂移事件补对称遍历——删除 owned 声明同发
  removed_drift 事件（最危险形态：操作者以为引擎已不存在而进程仍在跑）；
  用例断言声明已删 + probe healthy（进程未被杀）+ 事件在场。
- Ruling B5-13（F-2 采纳+深层缺陷）: converge CAS 耗尽 → converge_incomplete
  可见；修复中发现并修掉**写前改内存态**缺陷（冲突后内存态与磁盘分叉 → 重试轮
  静默跳过 = 静默不收敛同族）——重构为「engines CAS → rec 落账 → state 落盘」
  顺序，rec 未脏可重试；用例 3-conflict 断言 incomplete + 状态未变。

处置：F-1/F-2 采纳修复（14 例测试文件全绿）；F-3（e2e 直写 state 绕过
write_state）记账——夹具层可接受，下次动改经 write_state；N-1（pkill 匹配面）
记录。

## 发版收口（0.1.16，2026-12-09）

- **合入**：PR #88 → main `6c96948`；CI 三门 @c25b987 全绿（评审处置批后）。
- **双端制品验收**：Mac 独立构建 @6c96948 → **tgz 全件跨平台逐字节相同**
  （`7adb298f…b400f` 双端同；gzip 头 0x03 双侧——**B 归一化首版实测生效**，
  判据回到 tgz 字面，tar 层判据保留兜底）。
- **发布**：tag `v0.1.16` @ 6c96948 → GH Release（验收原件 + sha256 清单）→
  publish.yml run **48297400645**：SHA256 校验 OK → `npm publish --provenance`
  **受理成功**（12:02:17Z `+ @atlaswork/atlasfabric@0.1.16`）→ registry 复核窗
  8 轮全 404 → **运行取消**（复核窗耗尽后人工取消以解锁日志；未重发防 409）。
- **发布运维注记（npm 写路径异常窗）**：publish 受理与 packument 可见性分离
  **约 80 分钟**（13:20Z 起 dist-tags.latest=0.1.16 可见；npm status 全程
  Operational）。处置=等可见性、不重发（重发在版本迟到落地时 409、在真丢失时
  才有效——以 packument 直查为判）。记账为发布操作规程增补：复核窗超时后先
  packument 直查再决定，不自动重发。
- **registry 三验**：①latest=0.1.16；②`dist.integrity`
  sha512-1fVwx08B6lv…euw== == sha512(验收原件) 逐字节；③npm pack 取件
  sha256 = `7adb298f…b400f` == 验收原件；④SLSA v1 provenance 在案。
- **收口批**（本 PR）：CHANGELOG 翻「正式发布」+ 本节。

## 任务分解（5a，TDD）

- [ ] T1 回滚矩阵 stub 用例（RED 3 例：switch 失败回滚/抢注回滚/start 失败清理）
- [ ] T2 就绪门禁三态一致性（probe/视图/池 dry-run 同源断言）
- [ ] T3 卸包恢复（removing 窗口回归 + 中断收敛 + failed 重装）
- [ ] T4 配置漂移语义（PUT 不重启 + 诊断事件）
- [ ] T5 e2e 步 31 + 版本位 0.1.16 三镜像 + 双 CHANGELOG

（任务实施随认领板走；5b 细化定稿在 5a 合入后。）

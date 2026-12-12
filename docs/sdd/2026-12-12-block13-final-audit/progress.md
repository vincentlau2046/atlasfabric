# SDD ledger — 块13 收官审计（0.1.24）

> 计划：docs/sdd/2026-12-12-block13-final-audit/progress.md（本文件）
> 基点：main @2e6cf42（PR #111 合入后）；npm latest=0.1.23
> 角色：vince-pc 实施 + 发版；Mac 方案评审 + darwin 面复核

## 一、迁前审视（migration-review.md §1）

- 本块性质：**审计与收口块**（非功能迁移）——对 0.1.x 各块挂账项逐项复核、三分类处置、文档化已知限制、发布 0.1.24。无新功能面；触及面=挂账项各自的最小修 + 已知限制文档。
- 基线快照：0.1.23 发布闭环（npm latest=0.1.23，registry 原件四验对账毕）；CI 门禁四检查；impl-line 空闲。
- 硬规则沿用：0.1.x patch 位（0.1.24）；一切经 PR；TDD；fixture 脱敏。

## 二、审计范围（挂账全清单——三分类框架）

**分类定义**：A=本版修（真缺陷/低成本高价值）；B=文档化为产品已知限制（现状合理、显式记录）；C=用户裁决位（产品方向/取舍）。

| # | 项 | 来源 | 现状要点 | 草案分类 |
|---|---|---|---|---|
| 1 | enabled 双写口收敛 | O5 已知限制①（HIGH） | 草稿保存×立即开关两路径 CAS 基未收敛，并发窗口 enabled 态可被重锚后 fp 覆盖 | **A**（收敛方向：单写口化——立即开关路径经同一草稿提交面；需 O5 面读核） |
| 2 | 凭据 generation 网关字段 | O5 已知限制② | 轮换不推进 fp，无代际面（跨层：需网关新字段+配置版本原子提交） | **C→A 部分先行**（网关字段设计裁决须用户/评审；若裁决不做则 B 文档化） |
| 3 | 外部托管 key 移除路径放行 | O5 已知限制③（终审必点名） | 显式 null 提交被网关探测门拒，不可持久化 | **A**（网关探测门对 removal-only 放行——端点摘除路径；TDD 钉） |
| 4 | 近 7 天趋势口径 | O5 已知限制② | 四窗柱状非逐日序列 | **B**（现状如实；逐日序列随读面演进——0.1.24 不动） |
| 5 | 三协议 dry-run 复用 openai 形 | O5 已知限制③ | responses 不独立实发 | **B**（桥语义等价性成立；标注已做） |
| 6 | 模型网格 spec-backed 不可 disable | O5 已知限制④ | 声明面恒可路由 | **B**（语义锁定有据；随 floor 语义变更重审） |
| 7 | requested_model 语义与存量迁移 | O3 延窗 | 语义/存量迁移方案未定 | **A/C**（读核后定：小改即 A；涉迁移即 C 提用户） |
| 8 | params docker env 通道 | O3 延窗 | docker env 透传通道缺口 | **A**（读核 O3 S4 docker 引擎面后定） |
| 9 | publish.yml 复核步加长 | O6 发版收口（第五例加重） | 传播超窗 8 轮 585s 判红 ×5；新形态=publish exit 0 写延迟落账 | **A**（双修：退避窗加长 + 「time 表在册即止」提前止——复合判据已入 ledger） |
| 10 | tests 路径 impl 线判定 | O6 S4c 机制观察 | packages/**/tests/** 计 impl 线（修复类小 PR 被阻塞过） | **A**（check-impl-lines.sh 增 `packages/**/tests/**` 豁免——gate 自测先行） |
| 11 | Swift 二进制供应链 | O6 R-O6-1 + 波11#1 | 工件 PR 未开（0.1.23 不等工件）；白名单 schema 需 platform+格式断言 | **A**（随 Mac 工件 PR 落地项；审计=schema 升级入 build-product.mjs+工件到位后复验。前置=Mac 开线） |
| 12 | console __APP_VERSION__ bump | O5 Minor | footer 版本滞后产品位 | **A**（随 0.1.24 版本位一并） |
| 13 | read_bearer_key / TRAY_HELPER 最小化 | 波11#1/#2 | 设计内保留；审计若求最小化则单点回收 | **B**（现状有据——同信任域无特权增量；文档化即可） |
| 14 | 真回环慢头 deadline 测试 | 波11#3 可选 | S4b-3 上界≈2×timeout 有界；测试为 mock 形 | **B**（可选增强，不阻收官） |
| 15 | favicon 404 | O5 Playwright nit | index.html 无 icon link | **A**（一行 link+资产或 data-uri；随 console 面） |
| 16 | Mac gh 孤儿 draft ×3 | 0.1.22 运维 | Mac 作业目录遗留 | **C**（Mac 侧清理位——提醒非阻塞） |

## 三、Rulings（草案期——待 Mac 评审）

- **R-A24-1（块性质与边界）**：收官审计=**逐项复核+最小修+文档化**，不做跨块新功能（generation 字段若用户裁决做，范围单列；否则文档化）。理由：收官=收敛已知面，非开新面。代价：若评审认为某项需大改，升 0.1.25 另列。
- **R-A24-2（已知限制文档化产物）**：新增 `docs/known-limitations.md`（面向用户/运维：每项现状/影响/规避/重审窗口——审计 B 类全落此文档，随 0.1.24 发布）。
- **R-A24-3（发布形）**：0.1.24=修一批+文档；发布链同 O6 流程（双端验收→tag→Release→publish→三验）。

## 任务分解（草案——待评审）

- [ ] S1 挂账项逐项现状核实（A 类 8 项读核：1/3/7/8/9/10/12/15——各出复核记录）
- [ ] S2 A 类修复批（TDD 逐项；范围以 S1 复核为准）
- [ ] S3 docs/known-limitations.md（B 类 7 项文档化）
- [ ] S4 版本位 0.1.24 + 双 CHANGELOG + __APP_VERSION__
- [ ] S5 验收（双平台单测+e2e+三镜像）+ 发版链 + closeout

（设计状态：草案 v1——待 Mac 方案评审后实施）

## 评审收编 v2（2026-12-12 Mac 方案评审 @6929cd8——inbox 回执；PR 评论全文待网清补读）

- **框架/Rulings 全认可**（R-A24-1..3 ✓）。
- **四项 A 类裁量定见**：
  - **#1 单写口保留回滚语义**——enabled 双写口收敛为单写口时，回滚语义必须保留（收敛≠删除回滚路径）。
  - **#3 removal-only 只放行该形态**——网关探测门仅对 removal-only（显式 null 摘除端点）放行，不放宽其他形态。
  - **#9 复合判据+20min 窗**——publish.yml 复核步：复合判据（time 表+versions 表+403 语义）落地 + 总窗加长至 20 分钟。
  - **#10 豁免成立**——impl-line gate 增 `packages/**/tests/**` 豁免（gate 自测先行）。
- **挂账补两条 B 类（Mac 补遗，总 18 项）**：**#17 O4 池路径冷却**、**#18 O4 revoke 窄窗**（读核 O4 ledger 后落 known-limitations 文档）。
- **#16（gh 孤儿 draft 清理）移交 Mac 承接**——本块清单除名（提醒位保留在 Mac 作业面）。
- **#11 编译位就绪**：Mac swiftc 位待本块 **S2 白名单 schema 落地即开线**（工件 PR）——S2 的 native-allowlist.json schema（platform+期望格式断言）是 Mac 开线前置。

### 任务分解 v2（18 项挂账）

- [ ] S1 挂账项现状核实（A 类 8 项读核：1/3/7/8/9/10/12/15——各出复核记录；本地读面网络无关）
- [ ] S2 A 类修复批（TDD；#1/#3/#7/#8/#9/#10/#11-schema/#12/#15；#9 窗=20min+复合判据；#10 gate 自测先行；#11 schema=白名单条目 platform+格式断言——Mac 开线前置）
- [ ] S3 docs/known-limitations.md（B 类 9 项：4/5/6/13/14/17/18——O4 两条读核后落稿）
- [ ] S4 版本位 0.1.24 + 双 CHANGELOG + __APP_VERSION__
- [ ] S5 验收（双平台单测+e2e+三镜像）+ 发版链 + closeout

## S1 现状核实记录（2026-12-12 vince-pc——A 类 8 项逐项读核）

1. **#1 enabled 双写口（实锤）**：CloudWorkbench.tsx :383 草稿保存体带 `...(draft.enabled !== serverEnabled ? { enabled: draft.enabled } : {})` + :345-354 开关独立路径（cas:"latest"）——同字段两写口；草稿 fp 可重锚（:59/:276 freshFp）⇒ 陈旧 enabled 骑新 fp 覆盖。**修法（定见：单写口保留回滚）**：enabled 剥离草稿提交体与 dirty 追踪（开关=唯一写口，revertEnabled 失败回滚=回滚语义保留；草稿保存只管 URL/key 面）。
2. **#3 探测门三路径死锁（实锤）**：server.py :4155 `base_changed && key_action=="keep" && key存在` → 400 destination_key_unconfirmed；external key 下 :4131 replace→400 / :4136-4140 none→400 ⇒ external key + 端点移除无合法路径。**修法（定见：removal-only 只放行该形态）**：destination_key_unconfirmed 门豁免「纯端点移除」（changed_protocols 全部 post_base 缺失且 key_action=="keep"）——重指向仍守门（泄漏向量不变）；移除后 post_base 空 → 探测门既有 continue 跳过（:4161-4163 实核）。
3. **#7 requested_model（改判 B）**：v6 schema 语义分列（requested/actual_model_id）+ S3c-2 单点脱敏在案；O5 ledger :154 实证「历史暴露面实际不存在」（pool_summary 列 0.1.17 起才有值，晚于脱敏落地）——**改判 B，文档化闭环**。
4. **#8 真身=docker 端口契约通道（勘误）**：O3 ledger :147(c)——发射硬编码 `-p spec.port:spec.port`，真镜像（固定内部端口）无法接入；「params docker env 通道」为转述漂移。**修法**：spec 侧 `container_port` 可选表达（默认=spec.port 零行为变化）——`-p spec.port:container_port`；校验 int 1-65535；O3 R-O3-7 同窗项一并核对（bind-mount 四延窗项留已知限制文档）。
5. **#9 publish.yml 复核步（实锤）**：现态 8 轮退避 15/30/60/120×4≈585s、单一探针 `npm view dist.integrity dist.attestations`。**修法（定见：20min+复合判据）**：curl packument 复合探针——time 表在册（写路径权威）+ dist.integrity + dist.attestations 三要件齐即止；time 在册而 integrity 未达=读滞后继续等；总窗 20min；超窗报文区分「写未落（可安全重跑）」与「读滞后（勿动）」。
6. **#10 gate tests 豁免（实锤）**：check-impl-lines.sh classify() :44 `p.startswith("packages/")` 无 tests 豁免。**修法（定见：豁免成立）**：`packages/**/tests/**` 豁免（impl-lines-gate.sh 自测新增用例先行）。
7. **#12 __APP_VERSION__（实锤）**：vite.config.ts define 注入 console package.json version；0.1.24 版本位时同步（S4 一并）。
8. **#15 favicon（实锤）**：index.html head 无 icon link。**修法**：inline SVG data-uri link 一行。

## S2/S3/S4 勾账（2026-12-12 vince-pc）

### S2 A 类修复批（9 commit 全 TDD）

- **#10 gate tests 豁免**（c4b0372）：check-impl-lines.sh `packages/**/tests/**` 豁免；自测三新用例（纯 tests 豁免/混合计入/不反向卡）全量 18 PASS。
- **#9 publish.yml 复核步**（2f79b97）：20min 窗+复合判据（time 表/integrity/attestations 三件齐即止）+三态超窗报文（写未落可重跑/读滞后勿动/探针网络失败结果未知）；探针缺陷两连修实证（install-v1 简化 packument 不含 time 表改全量；探针慢窗不得误判写未落）；成功路径真 registry 直测过。
- **#3 removal-only 免确认门**（c4cefb0）：destination_key_unconfirmed 豁免纯端点移除；external 形态构造（managed 建档→删 secret→env 补位）；混合形态不豁免；云 HTTP 63 passed。
- **#1 enabled 单写口**（62122eb）：保存体剥离 enabled（开关=唯一写口，revert=回滚语义）；竞态序列钉 RED→GREEN；云工作台 15 passed。
- **#8 container_port**（2ba2ef1）：spec 可选容器内侧端口（缺省零变化；写校验+发射兜底；不入宿主冲突表）；docker 双文件 119 passed。
- **#11 白名单 schema**（69d7038）：条目 {sha256,platform,format}+交叉断言（platform↔路径/format↔magic）+sha 锁+exec 位；独立桩验五态。
- **#15 favicon**（c10f29b）+ **#12 版本位四镜像**（676b53d，console 0.1.15→0.1.24 随 bump）。
- 首验假绿教训：#11 负例批首跑扫空树（后台全量构建冲掉植入文件）——重验以文件在场前置断言守住（verification-before-completion 实例）。

### S3 known-limitations.md（b1060fe）

B 类九项落稿（#4 趋势口径/#5 dry-run 复用/#6 声明面锁定/#7 requested_model 闭环/#13 托盘凭据面/#14 deadline 上界/#17 池路径冷却/#18 revoke 窄窗 + **O3 R-O3-7 bind-mount 延窗族归并**——denylist 余项四条入册）。

### S4 版本位（676b53d）

四镜像 0.1.24（product 三处+console 包——#12 收口）；双 CHANGELOG（root [0.1.32]/product [0.1.24]，offset 惯例核对无碰撞）。

## 发版收口（2026-12-13 vince-pc 发版主责；发布链全记录）

1. **合入**：PR #112 merge → main `0f9f62a`（CI 四绿 @606b643；插曲：2ba2ef1 git add 首条 pathspec 含不存在路径零暂存致 engines.py 滞留工作树——本地绿/CI 红盲区，CI 实证抓获补 4fda53a，教训入 commit）；PR #113（Mac darwin 工件）接力合入 → main `d3437e2`（白名单双锁首版兑现）。
2. **构建对账**：main 合并提交构建 sha256=`26a386a3…852`（60,262,261 B）＝分支头构建＝提交树重建（三数据点）；包内 darwin 树 `af-tray-helper` sha256=`09698c64…dca3` 与 Mac 编译位**逐字节同**（白名单 schema 交叉断言+staging content-is-lock 全链实证）。
3. **tag/Release**：`v0.1.24` annotated @d3437e2（tag message sha 手误即觉即改——删重打变量注入防再犯）；Release 双资产，GitHub digest=`26a386a3…852` 逐字节同。
4. **publish**：run `48997895188`——publish+复核双 success（**新 20min+复合判据复核步首战过，无超窗判红**——#9 修复实战验证）。
5. **三验（发版端独自）**：①integrity sha512 逐字符 MATCH ②attestations URL+SLSA v1 在案 ③dist-tags.latest=0.1.24 ④registry 原件下载对账（见下补记）。
6. **closeout**：双 CHANGELOG 翻正式发布（本 PR）；0.1.x 计划块全闭环（O3 0.1.20/O4 0.1.21/O5 0.1.22/O6 0.1.23/块13 0.1.24）；遗留=工件 linux ELF 对称贡献（vince-pc，N-O6-4 候选 a 落地层）、L1/M1 真机窗口（runbook 入主线待用户协调）。

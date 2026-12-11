# SDD ledger — plan: 块10 O4 OAuth 与 Provider 余量（0.1.21；接块9 O3 ledger）

设计状态：**v2（2026-12-11；Mac 方案评审「方案成立无阻断」@PR#101 评论——R-O4-1..6 全采信，F-O4-1..4 收编入设计；S1 已落地 267f7de）**｜
裁决依据：[gateway-pool-ux-optimization.md](../../architecture/gateway-pool-ux-optimization.md) **D2 + D6**（用户 2026-12-09 确认 D1–D7）｜
范围：D2 双凭据（api_key + 合规公开 Codex OAuth 账号池）+ D6 三层余量采集（声明式探针/响应头捕获/Provider 账本 v6）｜
非目标：五区 UI（O5）、私有客户端订阅接入（D2 克制红线永不在案）、非 Codex 的其它 OAuth provider（首期仅 Codex）、引擎域（O3 已收）｜
回退动作：patch 位回退；requests.db v6 走 upgrade.py 整代备份链（启动前），回退=整代恢复；secrets/oauth 新域独立目录可整体移除｜
红线重申：oauth 仅官方开源公开协议；`secrets/` 永不入产物与日志；管理 GET 不出凭据明文（掩码/元数据 only）。

## 一、迁前审视（migration-review.md §1）

### 基线与范围
- **源/目标仓 SHA**：AF `origin/main` `597efe3`（0.1.20 已发布，O1/O2/O3 已合）；IF 冻结 `8c9f490` 本轮零触达。
- **生产/已合/分支/提案**：生产 = vince-pc NInfer 路径（不涉）；已合 = O1/O2/O3；本 ledger = 提案。
- **边界一句话**：用户在 AF 网关为云端源配置 api_key 或登录合规公开 OAuth 账号（首期 Codex），网关按余量/冷却自动选号注入凭据，余量三层可见（探针/响应头/账本）。
- **输入**：cloud.json（CAS 既有）、cloud_presets.json（九预设，quota_probe 增量声明）、OAuth 授权流外部端点、上游响应头、requests.db。
- **输出**：`secrets/oauth/<account_id>.json`（0600）、oauth 账号池选号、`/admin/oauth*` 管理面、`/admin/quota*`、`/api/metrics/providers`、requests.db v6。
- **状态写入者**：oauth.py（账号文件唯一写者，单飞锁内原子落盘）；quota.py 只读采集；requestlog v6 迁移走既有 upgrade.py 前置。
- **外部依赖**：Codex OAuth 端点（PKCE/Device/refresh/quota-window——常量集中一处，单测 fixture 化）；上游响应头（可缺）。
- **必须保留的失败行为**：cloud_secrets.env 既有语义不动；O1 冷却双指纹/阶梯熔断不变；requests.db 既有列/读面不变（v6 只增列）；429 语义（Retry-After 文法解析）不变。

### 逐项过清单（migration-baseline.md @597efe3）

| 清单 ID | 现状证据 | 本次处置 | 影响与验收口径 |
|---|---|---|---|
| A01 产品发布（baseline:21） | 构建审计含原生扩展禁令 + 白名单（O1 落） | **保留守住** | oauth.py/quota.py 纯 Python 零新依赖（httpx 已 vendor）；`secrets/` 不入构建产物（白名单既有）+ 新增「oauth 域文件不入包」审计断言。验收：双端同 sha |
| A07 存量数据（baseline:27） | requestlog SCHEMA_VERSION=5 有序迁移（requestlog.py:31-78）；cloud_secrets.env 0600（cloud.py:48-54）；upgrade.py 整代备份（MANAGED_STORES） | **纳入** | v6 顺序迁移增 provider 归属列（table_info 判存 + PRAGMA user_version）；启动前 migration_pending → backup_data_root → migrate，失败 fail-closed；`secrets/oauth/` 新域 0600（唯一写者 oauth.py 单飞锁内原子落盘临时文件+rename）。验收：v5→v6 迁移用例（含中途失败回滚）+ MANAGED_STORES 是否纳 secrets/oauth 待 S1 首步重锚定（备份面裁决随实锚） |
| A09 各槽验收（baseline:29） | e2e 步 1-34 既有 | **纳入** | OAuth 真机授权流（浏览器/设备确认）与真实 provider 探针涉真实账号凭据——CI 只跑 fixture 化单测/e2e（mock OAuth server + 合成响应头），真实登录流归用户手工验收（不进 CI、不进公开仓）；e2e 增离线步（mock 面） |
| A12 能力包断层（baseline:32） | O3 已收 Linux 半边 | **不适用** | 与本块无交集 |
| A02/A03/A04/A05/A06/A08/A10/A11 | O1/O3 已收或 UI/引擎/基建域 | **不适用** | UI 归 O5；quota 视图 API 为 O5 预留数据面 |

### A07 持久配置 PR 检查（slot-12 契约）
- 唯一读写者：`secrets/oauth/<account_id>.json` = oauth.py 单飞锁内唯一写者（读面掩码）；requests.db v6 = requestlog 有序迁移唯一写者；cloud_presets.json quota_probe = 仓内预设文件（用户可 override 于 `<root>/config/cloud_presets.json`，load_presets 既有机制）。
- 版本与旧格式：无 schema 破坏（v6 增列向后兼容；oauth 新域独立）；cloud_secrets.env 不动。
- 预设与覆盖：quota_probe 声明走 presets override 既有链。
- 失败/回滚：迁移失败 fail-closed + 整代备份恢复；oauth 落盘原子写；refresh 失败账号标 expired 不中断服务。

### 新发现问题（实锚注明）
- **N-O4-1**：O1 冷却键 `cloud:<provider>`（pools.py:146）为 endpoint 级——账号池换号对池透明（选号器在注入层），账号级冷却独立小账本，不动 O1 语义（→R-O4-1）。
- **N-O4-2**：proxy.py:371 `UpstreamResponse.headers.get(name)` 为第二层捕获天然挂点；响应体透传零改动。
- **N-O4-3**：MANAGED_STORES 当前清单未含 secrets 域（upgrade.py:28 待 S1 首步精读定备份面——secrets 是否入整代备份涉「备份含密」取舍，S1 给裁决）。
- **N-O4-4**（S7 实锚）：安装包形态（product-e2e）的 OAuth 端点 fixture 化无注入点——单测经参数注入，装包后网关进程只认 `CODEX_OAUTH_ENDPOINTS` 常量。落法 = `ATLASFABRIC_OAUTH_ENDPOINTS` 环境变量（JSON 对象端点键 → URL）经 `endpoints_with` 单点合并覆盖缺省；不设 = 常量原样（生产零影响）；非法配置 fail-closed（绝不静默回退真端点外连）；显式参数注入仍优先（单测面不变）。a61c122。

### 停止条件核查
不触 IF 仓；不改宿主外部文件；不破坏 CAS/upgrade 链；真实凭据永不入仓/入 CI/入日志；OAuth 外部端点 fixture 化隔离。**无阻塞。**

## 二、方案（migration-review.md §2）

**推荐做法（S1–S7）**——复用 cloud.py secrets 域纪律与 presets override 链；**备选** = 引入第三方 OAuth 库，**拒**：新增依赖面（纯 Python 审计负担）+ D2 限定单协议（Codex）自研量小且可控。

- **S1 oauth 存储域**：`secrets/oauth/<account_id>.json`（0600：access/refresh_token、过期、scope、掩码元数据）；读写经 oauth.py（cloud.py `_secrets_lock` 同族锁）；管理 GET 只出 `{account_id, provider, expired, expires_at, quota_hint}` 掩码面；MANAGED_STORES 备份面裁决（N-O4-3）。
- **S2 Codex OAuth 流**：PKCE + Device 授权（授权 URL/设备码生成、轮询完成、token 交换）+ 刷新；外部端点常量集中 `oauth.py` 顶部（单测 FakeOAuthServer fixture 替换）；`POST /admin/oauth/login`（发起→设备码返回用户）+ `GET /admin/oauth/login/<id>`（轮询态）+ `DELETE /admin/oauth/<account_id>`（注销删档）。
- **S3 账号池选号器**：候选 = 该 provider 未冷却未过期账号 → 按余量（quota_hint）降序 → 单飞取 access_token 注入 `Authorization`（cloud 转发路径注入点）；429 → 账号级冷却账本（重置窗口 Retry-After/5h 窗）+ 切号重试（一次）；无号可用 → 既有 401/403 面语义不变。
- **S4 quota 第一层**：cloud_presets 增可选 `quota_probe`（请求路径 + 点号字段路径映射 total/used/remaining/currency，**纯数据零 eval**——路径文法 `[A-Za-z0-9_.]` 白名单校验）+ Codex 原生 5h/周窗口查询；60s TTL 缓存；`GET /admin/quota` / `POST /admin/quota/refresh`。
- **S5 quota 第二层**：proxy.py UpstreamResponse 处挂 `QuotaHeaderStore`（内存 TTL）——解析 `anthropic-ratelimit-*`/`x-ratelimit-*` 已知头名白名单，数值入账、原始头值不落日志；`/admin/quota` 并入展示。
- **S6 quota 第三层**：requests.db v6 增 `provider` 归属列（顺序迁移 + upgrade.py 整代备份前置，N-O4-3 裁决落此）；`GET /api/metrics/providers?window=24h|7d|30d` 聚合（请求数/Token 三桶/429 计数）+ 可选预算警戒线（cloud.json provider 级可选字段，越线仅标注不熔断）。
- **S7 验收+版本**：e2e 离线步（FakeOAuthServer + 合成响应头 + metrics 聚合）；0.1.21 三镜像 + 双 CHANGELOG；真实 OAuth/真实探针手工验收清单（用户执行，不入仓凭据）。

**失败语义**：迁移失败 fail-closed（启动中止 + 备份在案）；oauth 落盘失败 → 账号标不可用不崩网关；refresh 单飞失败 → expired 跳过；探针失败 → 该 provider 无余量数据（不误报 0）。

**复用面**：cloud.py secrets 锁/0600 纪律、presets override 链、O1 冷却语义（不动）、proxy UpstreamResponse、requestlog 有序迁移、upgrade.py 备份。

## 三、Rulings（草案期）

- **R-O4-1（账号粒度边界）**：O1 池冷却键 `cloud:<provider>` 不变；账号选择/冷却为注入层内部账本（对池透明）。理由：换号对上游呈现同一 endpoint，池冷却语义（endpoint 级 401/403、target 级 404）保持单一事实源；账号级 429 冷却独立记账避免一个账号连坐整个 provider。代价：两层冷却并存需文档讲清；重审窗口=O5 总控台呈现时。
- **R-O4-2（脱敏红线）**：`secrets/` 永不入包/入仓/入日志/入管理 GET 明文（掩码 + 元数据 only）；错误脱敏集注册 refresh/token 失败形态（对齐既有出站错误脱敏）。
- **R-O4-3（探针纯数据）**：quota_probe 仅声明式点号路径（白名单文法），**禁 eval/动态执行**——D6 原文钉死。
- **R-O4-4（迁移纪律）**：v6 启动前 migration_pending → 整代备份 → 迁移；失败 fail-closed 不写库。
- **R-O4-5（头捕获白名单）**：仅解析已知 ratelimit 头名；原始头值不落日志。
- **R-O4-6（单飞刷新）**：进程内锁 + 距过期 <120s 阈值 + 原子落盘；并发刷新永不发生（refresh_token 轮转竞态防护）。

## 任务分解（TDD）

- [x] S1 oauth 存储域（RED：0600 落盘/掩码读/原子写/并发锁）——267f7de（+23 用例，全套 1255 绿；实锚：secrets 域已被 upgrade.py rglob 整树备份覆盖；真缺陷修复=mkdir 中间级 mode 侵蚀改逐级显式 0700）
- [x] S2 Codex OAuth 流 + 管理面（F-O4-1 写先于用：刷新失败两型分立——OAuthTransportError（响应未达/5xx/429）不落 expired 凭据保留、OAuthRejectedError 落 expired；RED=FakeOAuthServer crash 点注入轮转后响应不达）——d2ca685（+15 用例，全套 1270 绿；管理面 POST/GET login、GET accounts、DELETE 注销+撤销尽力而为；出站 trust_env=False 同 proxy.py 先例）
- [x] S3 账号池选号器（F-O4-2 冷却 TTL 分立：Retry-After 原值无 3600 钳或缺省 18000s；RED 钉 7200s 原值生效）——5c85a17（+17 用例，全套 1287 绿；注入点=server._cloud_credential 直路/池同面；直路 429→冷却+切号一次、无号回退静态 key 语义不变）
- [x] S4 第一层探针（R-O4-3 零 eval：路径文法 [A-Za-z0-9_.] 白名单+dunder 拒绝；探针失败=无数据不误报 0）——8fa7701（+17 用例，全套 1304 绿；cloud_presets.json 未增预设条目——真实探针路径为实现期事实不虚构，声明面走 override 链；hints 只读缓存——转发热路径不同步构建探针）
- [x] S5 第二层头捕获（F-O4-3 头名清单入账 + 非数值丢弃；R-O4-5 原始头值不落日志不存状态）——e61cd86（+13 用例，全套 1317 绿；挂点=直路最终响应接受处+池云候选转发处，白名单头名纯字典查询无重 IO；captures 实时并位不随视图 TTL 缓存）
- [x] S6 v6 迁移 + Provider 聚合（R-O4-4 迁移原子化——DDL 显式事务包裹中途失败整体回滚，RED 钉重复列注入；R-O4-7 备份面择「不入」，S1 断言随裁决调整）——6011a97（+9 用例，全套 1326 绿；v6 provider 列 + /api/metrics/providers 24h|7d|30d + budget_warning 越线标注不熔断；记账写入点 = S3 注入点同面直路 7 处 + 池 outcome 3 处）
- [x] S7 验收+版本 0.1.21（离线 e2e 步 35 + 三镜像 + 双 CHANGELOG + 手工验收清单）——a61c122（端点组环境变量注入点 ATLASFABRIC_OAUTH_ENDPOINTS，+8 用例）→ 3c3bd3f（e2e 步 35 离线合成链 + stub-oauth 桩 + ratelimit 头模式）→ 003b6cb（步 28/28b v6 门禁追平，S6 字面量滞留实锚）→ 6318308（S7 实锚视图复活路径，+2 用例）→ 收口 commit（0.1.21 三镜像 + 双 CHANGELOG + 手工验收清单 + 本节勾账；全套 1340 passed + 1 skipped + 19 subtests 绿）

## 评审收编（Mac fabric-reviewer @b330953 方案评审，2026-12-11；PR#101 评论）

结论：**方案成立无阻断**；R-O4-1..6 全部采信；D2/D6 两条盯防与脱敏红线全守住。F-O4-1..4 处置：

- **F-O4-1（Minor，S2）**：refresh_token 轮转「写先于用」——刷新响应到达后**先原子落盘新 refresh/access 再启用**；否则 crash 于「服务端已轮转、本地未落盘」窗口令账号永久 expired。S2 RED 含 FakeOAuthServer crash 点注入。
- **F-O4-2（Minor，S3）**：账号级冷却 TTL 独立取值（Retry-After 原值或 5h 窗 18000s），**不复用 O1 parse_retry_after 的 3600 钳**——两套语义分立并文档讲清。
- **F-O4-3（Minor，S5）**：头名清单钉死入账：`anthropic-ratelimit-requests-{limit,remaining,reset}`、`anthropic-ratelimit-tokens-{limit,remaining,reset}`、`x-ratelimit-limit-requests`、`x-ratelimit-remaining-requests`、`x-ratelimit-reset-requests`、`x-ratelimit-limit-tokens`、`x-ratelimit-remaining-tokens`、`x-ratelimit-reset-tokens`；非数值头值丢弃不崩；`retry-after` 仅作冷却输入不入余量展示。
- **F-O4-4（S1 裁决输入）→ R-O4-7**：备份面两案权衡后择一——**不入**（采 Mac 倾向）：回退丢号可重授权、代价低、不扩大静态密面（备份文件不携带活 refresh_token）；代价=restore 后需重新 device 授权。实现=upgrade.py rglob 扫描排除 `secrets/oauth/` 子树 + S1 对应测试调整（原「sweeps oauth accounts」测试改为断言排除）。权衡两案已如 Mac 要求写明，非默认取用。
- **S1 掩码面措辞对齐**：S1 已按实现落 `has_refresh`（掩码面）；`quota_hint` 属 S4 数据面非存储域，ledger 任务行措辞随本节对齐。

## S6b 处置（2026-12-11 O4 自察四项收口，主会话分级后单 commit）

- **S6b-1（#1）**：quota 探针 SSRF 守卫——cloud.probe 既有守卫提取为
  `probe_target_reject_reason` 复用（同口径拒 169.254.169.254），quota_probe
  目标出站守卫面对齐，拒绝 = 零出站尝试（RED 以传输层 spy 判别——元数据
  地址在多数环境本就不可达，连接失败会掩盖守卫缺失）。
- **S6b-2（#2）**：`poll_device_flow` 流态读-改-写整体收进 `_FLOWS_LOCK`
  （单飞对齐 R-O4-6，持锁跨 HTTP 往返同 refresh 单飞既有取舍）；RED 钉
  并发双轮询同 flow 恰一次 token 请求。
- **S6b-3（#3）**：select_account fail-open 回退静态 key 时发射既有异常账
  （`oauth_selector_fallback`，detail 只含异常类型名），行为不变、账面可观测。
- **S6b-4（S1 遗留候选）**：upgrade.py restore 重建目录树改 `_mkdirs_0700`
  逐级显式 0700（Path.mkdir(parents=True) mode 只落末级、中间级被 umask
  侵蚀——S1 存储域同款修法；旧代备份含 oauth 成员回填形态覆盖）。
- **记账（#4）**：`_oauth_ledger`/`_FLOWS` 纯进程内为 R-O4-1 既有口径——
  多进程部署不在 0.1.x 范围（重审窗口 = 多进程需求落地时）。

## S6c 处置（2026-12-12 commit 安全评审波，oauth.py 两项单 commit）

- **S6c-1（HIGH）**：凭据端点来源收紧——`endpoints_with` 单点出口每次
  合并后对**全表**校验：HTTPS 且属受信 provider 域白名单
  （`_TRUSTED_OAUTH_HOSTS`，当前 = 合成占位域，真实官方域实现期以官方
  公开文档核对替换），或字面环回 HTTP（127.0.0.1/localhost/::1，仅
  fixture 隔离形态 = ATLASFABRIC_OAUTH_ENDPOINTS 注入面 / 单测参数注入）。
  不合法 fail-closed 请求前拒绝、零凭据出站（RED 含 HTTP 层收编前实测
  外连被拒端点的 fail-open 证据）。
- **S6c-2（MEDIUM）**：端点配置错误固定文案
  `oauth 端点配置非法（检查端点注入来源）`——错误面不回显 key/value/
  注入配置文本（HTTP 层 RED 断言登录 502 响应体无被拒配置回显）。

## S7 收口（2026-12-12，vince-pc 实施）

**证据行**：
- **版本承载文件清单**：`grep -rn '"0.1.20"'` 全仓实况恰三处，全 bump 0.1.21——
  `packages/product/package.json`、`packages/product/gateway/pyproject.toml`、
  `packages/product/gateway/atlasfabric_gateway/__init__.py`
  （tests/test_version_mirror.py 钉三镜像同值，bump 后单跑绿）。实况另见
  `af-synthetic/stub-engine:0.1.20`——合成 docker 镜像 tag（步 34/catalog
  占位命名，随 0.1.20 引入、不随版本位滚动，**非版本承载，未动**）。
- **双 CHANGELOG**：根 [0.1.29]（上一条 [0.1.28]）+ packages/product
  [0.1.21]（上一条 [0.1.20]）；按先例 bump 时**不标**（正式发布），随发布
  收口翻（394c1ac → 0c8b21c 同序）。
- **e2e 步号**：步 35（既有 1-34 续编；docker 无关、**无 SKIP**——CI 必跑）；
  全量复跑同时暴露并追平步 28/28b requests.db 迁移门禁 v5→v6（S6 门禁只跑
  pytest 的字面量滞留，实得 `[1 6 1]`，003b6cb）。
- **手工验收清单**：本文件下节 M1-M3（空表待填；不入 CI、不入仓、凭据永不
  落盘仓内）。
- **全套**：`cd packages/product/gateway && python3 -m pytest tests -q` =
  **1340 passed, 1 skipped, 19 subtests passed in 495.54s**（版本 bump +
  复活路径修复同树；上一轮 run 出现 1 例 test_lifecycle 推理路由超时 flake，
  单文件复跑 12/12 绿，本轮全量复现未再现）。

**S7 实锚（e2e 暴露组合缺陷，6318308）**：`QuotaStore._build` 原判
`not expired` 才取 Codex 窗口——access 到期（或标记 expired）账号永远无窗
口，而热路径选号器（零网络纪律）同样跳过 expired → 组合成「账号过期即死」
（S3/S4 单测各自独立、均用未过期账号，组合缝无人钉；e2e 步 35f 以合成
access 寿命 1s 钉中）。修复：视图构建对 `has_refresh` 账号走
`fetch_codex_window`——先单飞刷新（成功清 expired 落档）再取窗口，终态拒绝
维持 expired、窗口 None 不误报；视图掩码态刷后重读不回显构建前快照。
+2 用例。选号器零网络纪律不变（复活由视图/刷新面完成后下一轮选号自然恢复
候选）；失败语义与 R-O4-6/F-O4-1 一致。

## S7 手工验收清单（真实凭据面——不入 CI、不入公开仓）

红线：三项均涉真实账号与真实凭据——**永不入 CI、永不入公开仓、凭据
（access/refresh token、账号文件内容、真实端点请求/响应）永不落盘仓内**；
回执只记执行人/时间/结果与结论性描述（不含任何凭据材料）。e2e 步 35 已用
离线合成桩覆盖同构机制面（device flow/单飞刷新/窗口/掩码面/聚合），本清单
验「真端点真账号」最后一公里。

| # | 验收项 | 步骤要点 | 执行人 | 时间 | 结果 |
|---|---|---|---|---|---|
| M1 | 真实 Codex OAuth 登录（用户自持账号） | 端点常量以官方公开文档核对后替换（oauth.py `CODEX_OAUTH_ENDPOINTS`，仓内保持 .invalid 合成占位）→ `POST /admin/oauth/login` 发起 → 用户在 verification_uri 真机确认 → 轮询 done → `GET /admin/oauth/accounts` 见掩码账号（expired=false）→ 数据面经该账号真实出请求 → `DELETE /admin/oauth/<id>` 注销撤销 | （待填） | （待填） | （待填） |
| M2 | 真实 provider 探针 | cloud_presets override 声明真实 provider `quota_probe`（官方公开用量端点与字段路径）→ `GET /admin/quota` 见 probe 数据（非 null、字段映射与真端点形一致）→ 断源形态如实（探针失败 = 无数据不误报 0） | （待填） | （待填） | （待填） |
| M3 | 预算警戒线实测 | cloud.json provider 级 `budget_warning` 设低阈值 → 真实流量越线 → `/api/metrics/providers` 行出现 `budget_warning {threshold, observed}` 标注且请求不熔断 | （待填） | （待填） | （待填） |

三项不阻塞 0.1.21 发布（机制面已由 CI 内单测 + e2e 步 35 覆盖）；M1 端点
常量替换属实现期收尾（脱敏红线：真实端点 URL 不入公开仓——经
`ATLASFABRIC_OAUTH_ENDPOINTS` 本机注入即可验收，常量替换随发布裁决）。

## 进入实现的最小记录（migration-review.md §2）

`设计状态：草案 v1（待 Mac 评审定稿）｜裁决日期与范围：D2+D6@2026-12-09；本块=O4 全量｜保留项：cloud_secrets.env 语义、O1 冷却语义、requestlog 既有列、presets override 链、secrets 脱敏红线｜必验平台与隔离方式：双端单测（FakeOAuthServer fixture）+ 离线 e2e + 真实 OAuth/探针用户手工验收（不入 CI）｜回退动作：patch 位回退 + requests.db 整代恢复 + secrets/oauth 目录整体移除｜负责端：vince-pc 实施；Mac fabric-reviewer 评审 + darwin 侧验收`

## 发版收口（2026-12-12，vince-pc 发版主责端）

- **合入**：PR #101 merge → main `72e597f`（CI 四检查全绿 @ef3090a：af-mainline / impl-line-gate / product-e2e 1m23s / test-build 10m24s；主线同步 93b6286 已并入分支）。
- **tag/Release**：`v0.1.21`（annotated）落在已验收构建提交 `ef3090a`；Release 资产 = 验收原件 tgz + sidecar .sha256（7b77a09e…37d3f746，60,132,312 B）。
- **publish**：run 48841713946（workflow_dispatch tag+expected_sha256）——SHA256 门禁过、发布本体成功（registry 在册实证）；复核步再现 0.1.20 同族传播超窗判红（8 轮 585s），「勿直接重发（409）」纪律执行，两连例固化。
- **传播窗**：publish 受理 ~17:5xZ → registry 可见（本轮三验时已在册，窗 ≤ 复核超时+巡检间隔，较 0.1.20 的 ~30 分钟未见恶化；publish.yml 复核步加长建议维持门禁基建专项挂账）。
- **三验（发版端 vince-pc 独自完成——release-verification-split 纪律）**：①`dist.integrity` 与验收原件 sha512 逐字符 MATCH；②attestations SLSA v1 在案；③`dist-tags.latest=0.1.21`；④registry tarball 下载对账 = 验收原件**逐字节同**（7b77a09e…）。四项全过，0.1.21 发布完整闭环。
- **Mac 侧记录**：终审通过（PR#101 终审评论——四重点逐验 + S1-S7/S6b/S6c 全 diff 读 + darwin 独立构建对账 + 本机全套复跑 1339 绿/5 例 darwin 环境预存差异经 main 同跑复现归零）+ artifact-accept 逐字节同；独立 integrity 复核邀请已发。
- **手工验收清单 M1-M3**（真实 Codex OAuth 登录/真实 provider 探针/预算警戒线）：ledger 空表待用户执行记账，不阻塞发布、不入 CI/仓，凭据永不落盘仓内。
- **Minor 记账（Mac 终审）**：池路径 429 账号冷却联动 → O5 总控台窗口（R-O4-1 同窗）；revoke 窄窗口 → 尽力而为语义可接受已记录。

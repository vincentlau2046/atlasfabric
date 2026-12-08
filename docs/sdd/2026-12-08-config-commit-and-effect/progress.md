# SDD ledger — plan: docs/architecture/atlasfabric-0.1.x-completion.md §1.2 块1「配置提交及生效」

- owner: vince-pc；分支 `feat/config-commit-and-effect`；base `b1ed4b0`（origin/main tip at PR open）
- 协同规则: docs/dual-machine-collaboration.md（collab v2）；版本位按合入序分配（预计 0.1.11，PR 内 bump + CHANGELOG）
- 依据: 定稿路线图 §1.2 表格「块1」+ WebUI 审视两条优先修复项 + 分工段第一批 RED
- 边界: 全程临时 HOME、独立 root、合成配置、回环 stub；不碰真机/权重/生产配置；fixture 脱敏（无明文密钥、无真实 provider 组合）

## 任务

- [x] T1 密钥页契约（先修）: SettingsPage 用真实脱敏 GET 形状渲染（`{id, ref, name?, created_at?}`，无 `key`/`key_digest`），不崩溃、只显示安全元数据；新增/吊销/轮换按意图写；既有秘密不回显、不占位回写；设置保存不再把脱敏列表重组为全量 PUT。
  - RED 证据: 6 用例失败于 `TypeError: Cannot read properties of undefined (reading 'length')`（keys.ts:58 maskKey ← SettingsPage.tsx:84），即审计 B5 渲染崩溃在真实形状下的复现（/tmp/af-011-red1.log）；类型层 RED = `tsc --noEmit` 报 `Property 'ref' does not exist on type 'KeyEntry'`（keys.test.ts:30）等 3 错。
  - GREEN 证据: `npx vitest run`（keys + SettingsPage）10/10；全套 console 门禁 58 文件 562 测试全绿、`tsc --noEmit` 0 错、`eslint .` 0 错（/tmp/af-011-green1.log, /tmp/af-011-console-full.log）。
- [x] T2 多域同代提交: 路由 profile + binding + 凭据一次受校验提交；保留各域 CAS；第二域校验失败或中断 → 零部分写入（无半代），重试不产生重复 ID；旧 API 兼容（单域 PUT 语义不变）。
  - 实现: `PUT /admin/config`（server.py `_handle_put_config`）——出现的域全量替换（与单域 PUT 同形同校验），`expected` 只覆盖提交域；校验阶段（形状/write-only 通道抽取共用 `_extract_profile_key_channel`/大小写歧义/引擎模型冲突/跨域 binding→profile 引用）零写入；CAS 预检任一 stale → 409 回执三域 current、零写入；写序 keys→profiles→bindings→secrets（CAS 先行、明文落盘在后）。`GET /admin/config/version` 轻量版本端点；三域 GET 折入 instance + config_version（域体与令牌同锁同快照）。
  - RED 证据: 7 用例首跑全数失败于 `/admin/config` 404 not_found（/tmp/af-011-red2.log）。
  - GREEN 证据: test_config_commit_http.py 7/7（/tmp/af-011-green2.log）；全量网关回归另录（见 T4 行）。
- [x] T3 旧草稿不覆盖新端点: 两个编辑者基于同一代竞争，仅一位成功；只改 binding 的后来提交不得用旧草稿 URL 覆盖较新端点（用两个合成端点核对实际收端 stub，不只看 GET JSON）。
  - 实现: RoutingPage 编辑快照扩展到 binding（`bindSnap`，loadRow 捕获、保存时与最新值比对，profile/binding 任一被他人改动 → conflict 拒写）；save 改为一次 `putConfigCommit`（profiles+bindings 子集、同 expected），拆分双 PUT 移除（部分成功面与重试重复 ID 面消除）；toggle（单域声明）仍走 putProfiles 不变。客户端 `putConfigCommit`（upstreams.ts）映射 409 {current}/400 {issues}/failed。
  - RED 证据: 4 用例首跑全数失败且原因各归其位——T3-A 旧代码成功无冲突提示（旧草稿 URL 覆盖 B 的 8009）、T3-B 旧拆分 PUT 全成功无 failed、T3-C `['u1','u2','u3']` 重复 ID 症状直现、T3-D 0 次 /admin/config 调用（/tmp/af-011-red3.log）。
  - GREEN 证据: samegen 4/4（/tmp/af-011-green3.log）；既有 RoutingPage 契约测试换到组合提交传输后全套 console 59 文件 566 测试全绿（/tmp/af-011-console-full.log）；`tsc --noEmit` 0 错、`eslint .` 0 错（/tmp/af-011-tsc.log）。
- [x] T4 有效代一致: 管理读与新请求看到同一有效代；保存后首个新请求命中新 stub；旧在途请求不换目标；不透明版本令牌（实例标识 + 变更域，不含秘密）。
  - 实现: 数据面 `read_effective_upstreams` 快照改持 `_ADMIN_WRITE_LOCK`（与提交互斥，profiles/bindings/凭据一次读全）；实例标识 `_instance_id = secrets.token_hex(4)` 每次 make_server 重生成（重启/回滚 → 客户端按实例+版本重取基线）；令牌 `cfg-<inst>-p<rev>-b<rev>-k<rev>`（变更域可由分量对比得出，无秘密）。
  - 证据: R1（在途不换目标不换凭据、新请求命中新 stub 新凭据、旧入场密钥 401 且不转发）、R4（提交回执/三域 GET/版本端点同 config_version）在 /tmp/af-011-green2.log；全量回归 /tmp/af-011-gw-full2.log（587 passed, 2 subtests, GW_EXIT=0）。首跑 /tmp/af-011-gw-full.log 1 失败（test_config_layering test_profiles_get_put 对 GET 整字典相等断言未纳入 T4 新增 instance/config_version 字段）——断言改超集形式并显式断言新字段存在后全绿，属契约测试随契约更新，非实现缺陷。
- [x] T5 健康节拍垫片: 可注入时钟/探测器的测试垫片；区分待探测/已验证/探测失败；间隔暂不支持热改时回执标明需重启监视器。
  - 现状核实: clock/prober 注入点与假时钟节拍/退避测试（到期不重探、到期重探、退避 2^n 封顶 16×、binding 换端点即刻重探）0.1.9 C 已有——本块增量 = 三态区分 + 回执。
  - 实现: health.py snapshot 未探测（含 binding 换端点失效）→ `pending`（不再冒充已测失败 down；审计「down 且无检查时间不等于已测失败」）；`/api/status` 增 `health_probe` 回执 `{interval_s, hot_reload: false, note 需重启}`；console `pending` 徽标「待探测」+ 非 ok 态置灰 + status 缺失降级派生 pending + 节拍回执行（route-health-beat）。
  - 证据: 旧契约测试先红（test_snapshot_states_before_probe / test_binding_change_invalidates_stale_result 断言未探测=down，2 failed）→ 更新 + 新增 test_pending_distinguished_from_probe_failed（未测 pending 无 last_checked；已测失败 down 有）+ test_status_health_probe_receipt（interval_s=60、hot_reload false、note 含「重启」）→ test_health+test_http_admin 34 passed（/tmp/af-011-green6.log）；console RED 3 failed（/tmp/af-011-red5.log）→ GREEN 19/19；console 全套 568 + tsc/lint 0 错（/tmp/af-011-console-full.log）；网关全量 590 passed（/tmp/af-011-gw-full4.log, GW_EXIT=0）。
- [x] T6 域矩阵文档: docs/architecture/config-domain-effect-matrix.md——七域（profiles/bindings/keys/security/health/engines/cloud）读写者与热生效/按周期/需重启矩阵 + 有效代/组合提交语义 + 外部直改边界（T8 承接项标明）。
- [x] T7 引擎声明语义: 声明-only 变更不成为运行值（需显式重新部署）；stub 期间改声明的卸包冲突语义。（完成记录与裁决见下文「T7 引擎声明语义」节；全量 596 passed GW_EXIT=0，/tmp/af-011-gw-full7.log）
- [x] T8 外部变更识别: 合法原子替换 + revision 变化可识别；坏候选（内容变 revision 不变/损坏）不发布半代，可诊断。（完成记录与裁决见下文「T8 外部变更识别」节；全量 600 passed GW_EXIT=0，/tmp/af-011-gw-full8.log）

## 放行证据（未执行的新门禁，全部须在隔离根以合成配置跑通）

1. 两位编辑者基于同一代竞争，仅一位成功；
2. 第二域校验失败或中断无半代；
3. 保存后首个新请求即命中新 stub，旧在途请求不换目标；
4. 合法外部改动可识别，坏候选可诊断。

## 第一批 RED（路线图「分工与首个交付」指定，先记录后实现）

- R1 改路由并轮转测试凭据 → 记录请求实际去哪个 stub、管理面与页面各看到哪一代；
- R2 两页基于旧绑定同时编辑（只改 binding 的场景，不得用两页同时改 profile 的既有 409 用例代替）；
- R3 引擎只改声明未重启 → 记录运行值是否被未重部署的声明改变。

## Rulings

- Ruling T1-a（列表源与类型）: 密钥列表源 = GET /admin/keys 脱敏读（路线图锚定端点），`KeysView` 类型修正为 `{id, ref, name?, created_at?}`；`putKeys`/`maskKey`/`PutVerdict` 从浏览器数据层删除——脱敏列表无法重建原秘密，全量替换 PUT 仍由服务端保留给 CLI/导入等持明文方（旧 API 兼容不受影响）。代价：依赖全量 PUT 的前端定制流程失去入口（本就不可用）。
- Ruling T1-b（意图写端点）: 新增 = POST /admin/security/keys（服务端生成、响应一次性回显 `sk-af-…`）；吊销 = POST /admin/security/keys/revoke（按 id）。前端 dup-id 判断删除（id 服务端生成，重名由服务端 400 透出）；「轮换」= 生成新 + 吊销旧（服务端无独立 rotate 端点；路由凭据与 profile/binding 的同代轮换由 T2 的多域提交承担）。代价：UI 不再支持自选明文值新增（安全换取；持明文方仍可走服务端旧 PUT）。
- Ruling T1-c（试验台）: TryCard 密钥值由使用者显式填入（列表脱敏后无从反取明文；不新增服务端试验端点）。空值提交给行内提示，不发起 /v1 请求。
- Ruling T2-a（子集提交语义）: `PUT /admin/config` 的 `expected` 只须覆盖提交域——未提交域不受他人无关变更牵连（keys 轮换不阻塞并行 binding 编辑）；编辑域自身的 CAS 保证「同代竞争仅一位成功」。代价：跨域的读-改-写竞态窗口比全量 expected 略宽，由 T4 版本轮询对账补偿。
- Ruling T2-b（中断窗口）: 写序 keys→profiles→bindings→secrets。线程级原子性由 `_ADMIN_WRITE_LOCK` 全程持有保证（快照读同锁，管理读/数据面只见旧代或新代）；进程崩溃窗口：profiles 已写 bindings 未写 = 旧端点+旧凭据（旧代一致）；bindings 已写 secrets 未写 = 新端点+旧凭据 → 上游 401 显性失败（fail-closed 可见，非静默错路由），重试收敛——与既有 A2/keys 单域裁决同则。要消除该窗口需 staging+指针换代（改盘上布局与读路径），不在本块范围。
- Ruling T2-c（跨域校验）: 组合提交内 candidate bindings 引用的 profile id 必须存在于 candidate（未提交 profiles 时为 current）——同代提交须完整；单域 PUT 维持旧校验（不 cross-check），兼容不动。
- Ruling T4-a（版本令牌形态）: `cfg-<inst8>-p<rev>-b<rev>-k<rev>` 半不透明结构化令牌——分量对比即得变更域（可调试、可 diff），不含秘密/凭据摘要；实例标识每网关进程唯一，重启后令牌必然变化 → 客户端不得跨实例比较单调数字。

## 安全评审处置（自动评审 3 项，T2/T4 提交后）

- Ruling S1（悬挂 binding，已修）: 实现曾用 `current ∪ candidate` 并集做跨域校验，违反 T2-c 裁决（candidate-only）——删除 profile 的同代提交可携带仍引用被删 id 的 binding 通过校验，留下悬挂 binding。修复：跨域校验移入 `_ADMIN_WRITE_LOCK`（CAS 预检后、任何写入前）并改 candidate-only（提交 profiles 即以 candidate 全集为准；未提交时以 current 为准）。RED→GREEN：test_r7（删除 u2 而 binding 仍引用 → 400 零写入；同时摘除 binding → 200）（/tmp/af-011-red4.log → /tmp/af-011-green4.log）。锁内判定 + 全体管理写方持锁 → 校验到写入无进程内楔入窗口；外部直改盘上文件归 T8。
- Ruling S2（鉴权与路由同代，已修）: 数据面原为「先读 keys 认证、后进锁读有效上游」两段读——提交可从两读之间楔入，鉴权代与路由代错位（如刚吊销的 key 多走一笔新路由）。修复：security/keys/命中解析与 `read_effective_upstreams` 一次锁内读全，401 判定与路由共用同代快照。结构性重构（行为保持），R1/R4 既有代一致性钉住测试全绿（/tmp/af-011-green4.log）。
- Ruling S3（部分提交残留面，已收敛）: 评审 HIGH「CAS 失败留部分提交」——进程内窗口实为封闭（CAS 预检与各域写入均在我方持有的 `_ADMIN_WRITE_LOCK` 内，全体管理写方持锁，无楔入可能；`except RevisionConflict` 仅防外部直改盘上文件）。采纳其可低成本收敛的子项：孤儿明文清理从 keys/profiles 阶段后置到三域 JSON 全部落定之后——后续写入被作废时不再留下已删槽位；明文落盘继续后置（T2-b 已裁决中断窗口不变）。staging+指针换代（消除崩溃窗口的根本方案）仍按 T2-b 不在本块范围。重构（行为保持），R2/R3/R3b/R5/R6 零写入断言全绿（/tmp/af-011-green4.log）。单域 bindings PUT 无跨域校验系旧 API 兼容语义（本块裁决不动；是否收紧归块2/3 讨论）。

### 二次评审处置（T7 期间自动化复审 T2 代码，2026-12-08 两项均判真已修）

- Ruling F1（引用完整性，已修）: 跨域检查原嵌在「bindings 已提交」分支内——bindings 未提交的 profiles 删除照样 200，留下悬挂 binding，docstring 承诺与实现不符。修法：锁内终审改为「提交后 bindings 全集（提交了 bindings 用 candidate、未提交用 current）⊆ 提交后 profiles」；profiles-only 删除仍被引用 → 400 指名并要求同代一并更新 bindings。单域 `PUT /admin/profiles` 同则（旧 API 删除须先摘 binding，或改组合提交同代完成）。RED：f1/f1b 200≠400；GREEN 后两个既有测试按新契约迁移（test_admin_full_set_replace 先摘 binding 再删 profile；test_profile_key_value_also_redacted 保住 u1 只增不删）。
- Ruling F2（半代，已修）: 原写序 keys→profiles→bindings 下，keys 的 CAS 被外部直改抢先冲突时 409「整笔作废」但 keys 已落盘——409 与磁盘状态不符，凭据 JSON 半提交。进程锁内不可楔入，窗口只在 T8 外部直改场景打开，但「409 = 零写入」是响应契约必须成立。修法：写序改 profiles→bindings→keys（凭据发布域最后落笔：前两域冲突零写入）+ keys 冲突时回滚已写域（写前内容快照，以磁盘现 revision CAS 写回；回滚再被抢 → 503 partial_commit_rollback_failed 显性半代回执）。裁决：回滚是 CAS 写，revision 合法前进（消耗过的代不可复用），不变量是内容零半代而非 revision 复位。RED：f2 profiles rev 3≠2；GREEN 全量 593 passed（/tmp/af-011-gw-full6.log）。测试法：unittest.mock 包 write_bindings，在处理器落笔前以真实 CAS 做合法外部改动 bump revision——确定性复现预检后楔入。
- 记账维持：单域 `PUT /admin/bindings` 仍不校验 profile 存在性（反方向悬挂：binding 引用未声明 profile）——旧 API 兼容裁决不变，归后续块统一讨论。
- 死代码处置：`_handle_put_config` 外层 try/except RevisionConflict 因内层回滚路径接管而移除（with 块提升，无行为变化）。

## T7 引擎声明语义（2026-12-08）

- **[x] T7** 完成（commits 见 git log；全量 596 passed GW_EXIT=0，/tmp/af-011-gw-full7.log）。
  - R3 记录钉（test_t7a，先写先绿——钉既有行为）：运行中只改声明，运行进程不受影响（原端口继续服务、无 watchdog、无自动重启、不因刷新 UI 动引擎）；数据面新请求跟随新声明寻址（新端口无人持有 → 503 engine_unavailable）；管理面已见新声明；显式重部署（stop+start）后才应用。三代可见事实：管理面=新声明，数据面新请求=跟声明（503），运行进程=留原端口。
  - 修复 1（test_t7c RED→GREEN，engines.py stop）：账本 pid 仍活着 = 我们 start/adopt 的进程，归我们停——原实现 classify 按声明端口探测，声明被改（端口失配）后 stop 判 "stopped" 只清账本不杀进程，运行引擎被孤儿化失控。现按账本 pid kill；foreign（声明端口被非账本进程持有）维持拒绝。
  - 修复 2（test_t7b RED→GREEN，server.py `_handle_packs_uninstall`）：所有权核验与 CAS 移除之间声明被并发改动（PUT /admin/engines 只靠文件 CAS、不持管理写锁）→ 原 CAS 循环按 ID 无条件 pop 静默吞掉；现锁外循环内比对 `cur != es` → 409 engine_modified_since_install + 回滚 installed 可重试 + 新声明保留（含核验时无声明窗内被新增的形态；声明被删则无可删照常完成）。测试法：mock write_engines 在处理器落笔前以真实 CAS 做合法并发改动，确定性复现。
- Ruling T7-a（R3 记录）: 「声明≠运行值」在进程层结构成立（start 冻结 argv/env；无声明 watcher）；数据面每请求重读 engines.json 按 `es['port']` 寻址——改声明后新请求即刻跟随新声明而非旧运行值，这是现状语义而非缺陷（503 engine_unavailable 是诚实回报「声明端口无引擎」）。是否改为「路由按账本运行地址直到重部署」属 E7 语义扩展，归后续块讨论——本块按审计要求只记录 + 钉住。
- Ruling T7-b（stop 归属按账本）: kill 依据从「classify 端口探测」改为「账本 pid 存活」——账本是我们 start/adopt 的所有权记录，端口探测只该用于地址判定不该用于所有权判定。代价：若账本 pid 被复用（进程死后 pid 被他人占用且账本未清），会误杀——pid 复用窗口极小且 reconcile 启动时清陈旧账本，接受。
- Ruling T7-c（卸包冲突语义）: 卸载窗内声明改动 → 409 + 回滚 installed + 保留新声明（引擎进程已尽力停止——消息如实，不声称引擎仍在运行）。重试卸载会命中所有权核验 409（snap 过期），操作者须先在引擎域处置声明——符合审计「卸包报冲突并保留新声明」。
- 记录（非本块缺陷）：包引擎 spec 的端口同时存在于 `port` 与 `launch.argv`（`--port <port>`），只改其一产生自相矛盾声明——重部署时新进程绑旧 argv 端口、就绪探测等声明端口 → 超时失败。`_validate_engines` 不做跨字段一致性校验。是否加校验归后续块讨论（本块测试按一致形状编辑）。

## T8 外部变更识别（2026-12-08，块1 gate4 收口）

- **[x] T8** 完成：写基线侧车 `config/.integrity.json`（每次 CAS 写成功落
  `{域: {revision, digest}}`，digest = 域体规范 JSON sha256）+ 诊断面
  （`GET /admin/config/version` 增 `integrity` 字段：ok/unknown/
  external_versioned/external_unversioned/corrupted）+ 坏候选门禁（组合提交
  CAS 预检后，未提交域 external_unversioned → 400 指名域 + 修复路径）。
  测试 tests/test_external_changes.py（ext0 基线全 ok / ext1 带版本外部改动
  可识别不阻断 / ext2 坏候选可诊断 + 门禁 + 同代重建 / ext3 损坏域诊断面
  不 500）。
- **顺序偏差自陈**：config.py 侧（_record_integrity/read_integrity）在端点与
  门禁测试之前先行落码——实现写基线时顺手完成；server 面与测试仍按 RED→GREEN
  （ext0–ext3 四测先跑：3×KeyError('integrity') + ext3 端点 ConfigError 500
  逸出，后 4/4 绿）。教训登记：纯文件层工具函数与消费它的端点拆开时，前者
  没有「先看到的失败」可看——后续任务一律以消费面测试为 RED 起点。
- Ruling T8-a（诊断面容错）: 损坏域不打满端点——version 端点对
  _generation_meta_locked 加容错（异常 → 三域 revisions null +
  `cfg-<inst>-degraded` 令牌 + integrity.corrupted 指名域）。degraded 令牌
  修复后必然变化（回到正常形态）→ 轮询客户端不会停在坏代上。其余管理 GET
  （三域正文）维持原 fail-closed 行为不动——诊断面是 version 端点自身。
- Ruling T8-b（门禁范围）: 只拦 external_unversioned（有效代不可信的形态）；
  external_versioned（revision 前移的合法外部原子替换）可识别不阻断——CAS
  按域 revision 照常保护，且操作者可能就是合法的外部工具（导入流），BLOCK
  它违背 gate4「合法外部改动可识别」的本意。提交域不受门禁约束（全量替换
  天然重建基线）。单域 PUT 不做门禁（旧 API 兼容，与 bindings-PUT 记账同批
  归后续块）。
- Ruling T8-c（基线非第二事实源）: .integrity.json 只服务诊断——基线更新
  失败不回滚域写（域已落盘为事实，诊断退化为 unknown 不阻断提交）；损坏的
  侧车本身 → 无基线可核（unknown），不产生误报 corrupted。
- 记录（测试事故，非产品缺陷）: ext0 首跑 keys 误报 unknown——自查为测试
  setUp 漏 write_keys（CommitTestBase 有、本类漏），keys.json 未落盘时
  unknown 是 read_integrity 的正确诊断。产品码零改动，测试补播种后 4/4 绿。

## 收工回执（2026-12-08，vince-pc 主写端）

- **块1 全部交付**（T1–T8 [x]，四条放行证据自测通过）；版本位 0.1.11（产品包）
  + 根 CHANGELOG 0.1.19 已入 PR。
- **PR #73 已转 ready-for-review**：CI 三查全绿（af-mainline / impl-line-gate /
  test-build）；正文含逐项证据表与验收门勾选。
- **待办交接**：① Mac 端支援角色 fresh-context 评审 + 同份合成验收独立复核
  （意见走 PR review，不直推）；② 合入须用户批准（红线：merge 由用户执行或
  按该次明确授权执行）；③ 合入后发版按授权触发 publish.yml，首发前
  `npm publish --dry-run`，双端对同一 SHA256 验收后 tag。
- 本端无受阻项；worktree /tmp/af-011-config 保持（PR 评审迭代用）。

## Mac 端 fresh-context 评审处置（2026-12-08，评审者 + fabric-main 双路 CONFIRMED）

- **评审结果**：Spec 轴零 findings（T1–T8 与 ledger 相符、Rulings 抽查未发现
  rubber-stamp、脱敏红线干净）；四门 Mac 独立复跑全绿（网关首跑 1 failed =
  t7a 时序抖动 → 复跑 600+2 全绿、vitest 568、tsc/eslint 0 错）；六项自陈
  未覆盖面全部核查，无推翻 Rulings 的新事实。报告副本：Mac /tmp/af-pr73-review-report.md（经 vince-pc 回收存档）。
- **[S-1] Important，已修（RED→GREEN）**：网关版本位漏 bump——`__init__.py`
  与 `pyproject.toml` 仍 0.1.10 而产品包已 0.1.11，制品自报（Server 头/
  /api/status/config export/gateway.lock）追溯失真。新增 tests/test_version_mirror.py
  钉三处一致（__init__ == pyproject == package.json），先红（「网关自报版本与
  产品包版本位脱节」）后绿。
- **[S-2] Minor，已修（测试预算）**：t7a 客户端 urlopen timeout=10 < 服务端
  ready 预算 60s + stop 宽限——Mac 慢机首跑真实复现超时假失败。test_packs_http.py
  的 call()（承载引擎生命周期管理调用）提至 90s；数据面 chat 快路径三处维持 10s
  fail-fast。测试侧预算修正，非实现缺陷；无法确定性演示 flake（非 TDD 可钉），
  以「Mac 首跑 traceback + 预算错配对码」为据。
- **[S-3] Minor，已修（评审者给定修法）**：组合提交回执在主锁释放后二次取锁
  快照——并发管理写楔入两锁间 → 回执为「本提交+他人」叠加代；极端边（楔入者
  致域损坏）对已成功提交回 500。meta 捕获移入主 with 块（写入+清理+快照同锁），
  响应发出在锁外不变。
- **[S-4] Minor，缓议（块2）**：console `upstreams.ts` 非 409/400 分支丢
  服务端 `message/failed_rollback/current` 回执——503 partial_commit_rollback_failed
  的处置指引到不了 UI。纯呈现面、触发极窄；console 契约改动宜与块2 版本轮询
  消费端一并做。
- **[S-5] Minor，缓议（格式批）**：`_handle_put_config` 主 with 块 20 空格
  缩进（历史块提升产物，合法）——纯格式，本 PR 内归一会显著膨胀已评审 diff，
  留下次触碰该函数时顺手归一。
- **残余边界记账**（评审 §3-1）：外部 CAS 写者楔入「回滚写回该域」亚毫秒窗 →
  lost update 静默（仅外部工具可触）——已补矩阵文档「外部直改」节。
- 评审环境回执：Mac 端 worktree /tmp/af-pr73-review，共享树零改动、未推任何
  分支（支援角色纪律遵守）。

## S-6 处置（2026-12-08，Mac fabric-main 交叉核验补遗，owner vince-pc）

- **[S-6] Important，已修（纯 docs/注释，无行为变更）**：域矩阵
  `config-domain-effect-matrix.md` 与 F2 后实现矛盾——:27 写序仍为
  keys→profiles→bindings 旧序（实际 profiles→bindings→keys，server.py
  write_profiles/write_bindings/write_keys 落笔序）；:33「全体管理写方持锁」
  论据不实（持锁者仅组合提交 + 单域 profiles/keys PUT；单域 bindings PUT、
  security 密钥意图写、engines/packs、importer 不持锁，靠域文件 CAS 串行；
  不变量仍成立但论据修正为「三域组合提交写方持锁 + 其余写方靠文件 CAS 串行」）；
  :37 缺 F2 回滚/503 partial_commit_rollback_failed 路径（补两阶段竞争语义：
  预检期被抢 409 零写入；写入窗被抢 → 已写域按磁盘现 revision 回滚，干净
  409 / 回滚被抢 503 显性半代回执）；server.py:824 注释同「全体持锁」表述
  同步修正。验证中另发现同类第五处：test_f2 RED 叙述「现行写序 keys→…」
  改「F2 前写序」。ledger 既有裁决条目（T2-b/S1/S3 含旧序与「全体持锁」
  表述）为裁决时点史实、F2 条目已按时间序记录取代关系，不回改历史。


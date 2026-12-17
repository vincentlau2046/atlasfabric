# AtlasFabric 已知限制（0.1.24 收官审计文档化）

> 面向用户与运维的现状说明：每项=现状/影响/规避/重审窗口。本清单由
> 0.1.24 收官审计（块13）从各块挂账项收拢文档化；A 类修复项不在此列
> （已修复，见各块 ledger 与 CHANGELOG）。后续版本随读面/语义演进重审。
>
> **0.1.32 三态处置批（#138）**：九项逐条对照 0.1.31 后代码实证复核——
> 8 项**保留**（接受态，依据/重审窗口逐条标注）、1 项**失效**（#4 显式
> 闭环记录完成使命）。V3 出口判据③「known-limitations 仅存接受态」
> 就此达成基线。

## 1. 云 provider 近 7 天趋势 = 四窗累计柱状（非逐日序列）

- **现状**：总览台「近 7 天调用趋势」卡实为四窗（近1h/近24H/今日/近7天）累计请求柱状对比（StatusWorkbench TREND_WINDOWS）。
- **影响**：趋势粒度为窗累计对比，读不出逐日起伏。
- **规避**：逐日粒度经 `/api/metrics` window 参数组合读取。
- **重审窗口**：O5 用量观测实测负载后随 metrics 读面演进裁决逐日序列升级。
- **处置（0.1.32）**：**保留**——窗累计为读面设计取舍；逐日序列归 Q08 指标可信度/O5 观测窗口（重审窗口不变）。代码实证：StatusWorkbench.tsx TREND_WINDOWS 四窗在位。
- **窗口重排（0.1.40 台账刷新）**：→ **v0.1.43（Q08 指标校验与观测增强，含本条重审）**。
- **收口（0.1.43 Q08，工作单 39cc）**：**已闭环**——`GET /api/metrics/daily?days=N`
  逐日序列端点（本地自然日桶+空日补 0）+总览台「近 7 日逐日趋势」卡（与多窗
  累计对比分离呈现）；口径入指标字典（docs/architecture/metrics-dictionary.md）。
  原四窗累计卡保留（改名「多窗口累计对比」，职责=窗间对比非趋势）。

## 2. 池控编排抽屉 responses 形 dry-run 复用 openai 形

- **现状**：dry-run 实发 openai/anthropic 两形；responses 不另发——复用 openai 形结果并标注「同 openai 形选择（openai 形桥语义）」（/v1/responses 无状态经 openai 形桥，池选择同一）。
- **影响**：responses 形 dry-run 非独立实发；等价性依赖桥语义「同选择」。
- **规避**：无（等价性由桥语义保证）。
- **重审窗口**：池选择分协议差异化时（Q38 D-Q38-1 备选「native 优选集」若未来立项）随 PoolsWorkbench dryRun 面重审。
- **处置（0.1.32）**：**保留**——等价性由桥语义单写口保证且 0.1.29/30 后更强（upstream_face_path 四面路径单写口，探测/路由/桥不分叉）；代码实证：PoolsWorkbench.tsx:575 标注在位（0.1.35 Q03 修正行号引用，原 611 系 T6 终修前漂移）。
- **处置升级（0.1.40 Q38，D-Q38-1 传输分流裁决）**：选择复用**保留**（responses 入站与 openai 形同一选择函数、同序同集——选择等价性与桥解耦）；**transport 盲区消除**——dry-run/explain 决策行新增 `responses_transport`（native=provider 声明 `native_responses` → /responses 面原形直发免桥 / bridge=responses 入站经 chat 桥），池控抽屉可逐候选展示；native 声明面=provider 记录 `native_responses`（契约 v1.7，写口归 3b 统一配置面）；能力盖帽（评审 Q38-4）：S2 无状态门禁不动，native 候选本期同样只服务 stateless responses，native ≠ 全量 Responses API 能力。——**收口（0.1.40，#167 已合 3332375）**。

## 3. 声明面模型（model_specs）不可经 UI 停用（**已收口 0.1.44**）

- **现状**：cloud.py `floor_models = enabled_models ∪ model_specs 键`——声明面模型恒可路由；UI 锁定呈现「可路由（声明面）」不给无效勾选（仅 user-added 模型可 disable）。
- **影响**：声明面模型无法经 UI 停用（需删 spec 或 provider 级 disable）。
- **规避**：provider 级 enabled 开关（整池停用）。
- **重审窗口**：网关 floor 语义变更（声明面可 disable）时随契约重审。
- **处置（0.1.32）**：**保留**——缓解面已更新：0.1.30 MP06 候选级 enabled（池内单候选停用，pools.py candidate_disabled 网关侧排除）+既存 provider 级开关；floor 语义变更仍待网关契约裁决（重审窗口不变）。代码实证：cloud.py floor_models 在位。
- **处置（0.1.35 Q03）**：**保留+契约钉死**（Mac fabric-reviewer #145 裁决）——floor 变更留 Q09；「可路由（声明面）」语义由池族测试锚定（test_pools_dataplane/selector），候选级 enabled 为池内停用正道。
- **窗口重排（0.1.40 台账刷新）**：→ **v0.1.44（Q09 配置交互+floor/model_specs 重审，收口本条）**。
- **收口（0.1.44 Q09 T4）**：**已关闭**——cloud.py `floor_models = (enabled_models ∪ model_specs 键) − disabled_models`（provider 级可选停用集，缺省/空=存量零行为差）；写口 provider-models disable（spec 键写 disabled_models，声明保留）/enable（移出+enabled 加回）/remove+add（僵尸清理）；serialize_providers 投影 disabled_models；CloudWorkbench 声明面解锁勾选（勾选=地板可达，T0 回归修复同链，保留「声明面」徽章）。存量字段向后兼容：回退后 disabled_models 被忽略=行为回 0.1.43。

## 4. requested_model 历史暴露面（实证不存在）

- **现状**：pool_summary 列 0.1.17（v5）起才有值，晚于记账脱敏落地（0.1.15-16）；现行 v6 schema 语义分列（requested/actual_model_id）+ S3c-2 单点脱敏（_acct_safe_model）在案。
- **影响**：无实证暴露面（历史行不存在）；本条为收官审计的显式闭环记录。
- **规避**：无需要。
- **重审窗口**：记账脱敏规则变更时随 v6+ schema 重审。
- **处置（0.1.32）**：**失效**——显式闭环记录完成使命：v6 schema（requested/actual_model_id 语义分列）+ S3c-2 单点脱敏（server.py _acct_safe_model）在案，历史暴露行不存在于任何已发布版本。代码实证两处齐全。
- **窗口重排（0.1.40 台账刷新）**：**核销**——0.1.47 文档终审（Q14）复核后移除本条。

## 5. 托盘凭据面与注入点（**已收口 0.1.46**）

- **现状**：①托盘内存态携带 gateway key（R-O6-4：同用户同信任域无特权增量；不落盘/不日志/不进菜单三处测试钉）②`ATLASFABRIC_TRAY_HELPER` env 覆盖=设计内开发/诊断注入点（仅接受在场可执行文件；缺席降级）。
- **影响**：能设 env 者同用户（可 PYTHONPATH/自跑代码）——无特权增量。
- **规避**：收官审计若求最小化，`read_bearer_key`/override 均为单点回收位。
- **重审窗口**：安全策略演进（admin 面专用凭据落地）时随 R-O6-4 重审。
- **处置（0.1.32）**：**保留**（设计内接受）——R-O6-4 同信任域无特权增量；不落盘/不日志/不进菜单测试钉在位；read_bearer_key/override 单点回收位在案。重审窗口（admin 专用凭据）不变。
- **窗口重排（0.1.40 台账刷新）**：→ **v0.1.46（Q11 性能与托盘体验，收口本条）**。
- **收口（0.1.46 Q11 T3）**：**已关闭（评审后维持保留语义=设计内接受并钉死）**——
  read_bearer_key 复核完成：状态读面已不调用（S4b-1 保留体），真函数三态钉
  落地（policy=off/无 key/异常→None，test_tray_state_slowpeer.py）；env override
  注入点=同用户同信任域无特权增量（R-O6-4）结论重申维持；两处单点回收位在案
  不变。后续若引入 admin 专用凭据再随 R-O6-4 重开。

## 6. 状态轮询 deadline 上界 ≈2×timeout（**已收口 0.1.46**）

- **现状**：tray_state 读体 deadline=monotonic 总预算 + socket timeout 逐操作钳制——末块可溢出一次 sock 超时（总上界≈2×timeout，有界）；测试为 mock 形（结构 pin+deadline pin）。
- **影响**：父进程活性监测单拍最坏 ≈2×timeout（非恰 timeout）；无无界路径。
- **规避**：无需要（urllib 无可取消传输；线程化取消与上界收益不成比例）。
- **重审窗口**：读面换可取消传输（httpx 升级谱系）时随带真回环慢头回归测试。
- **处置（0.1.32）**：**保留**——上界有界非无界（≈2×timeout 单拍最坏），线程化取消与收益不成比例；代码实证：tray_state.py monotonic deadline 分块读结构在位。重审窗口（可取消传输谱系）不变。
- **窗口重排（0.1.40 台账刷新）**：→ **v0.1.46（Q11 性能与托盘体验，收口本条）**。
- **收口（0.1.46 Q11 T3）**：**已关闭（上界收紧为真实钳住）**——真回环慢对端钉
  落地（慢头/慢体两态墙钟 ≤2×timeout×1.5，test_tray_state_slowpeer.py），
  且实证**滴流形原实现可越过 2×timeout 上界**（read(n) 跨 chunk 累积阻塞，
  deadline 判据只在 read 返回间执行）：read1 逐可用块+读前 deadline 判修复，
  总预算真实钳住；无 read1 注入面回退 read（42 存量 tray 测试全绿）。

## 7. 池路径 429 不联动 OAuth 账号冷却（O4 Minor）

- **现状**：账号级 429 冷却由 OAuth 余量/直连路径触发；池路由路径的 429 记账但不联动账号冷却（R-O4-1 冷却语义独立不变）。
- **影响**：池路径打满 429 时同账号不自动冷却切号（下一拍池冷却语义照常）。
- **规避**：账号池余量选号按余量降序天然分流；预算警戒线标注可见。
- **重审窗口**：O5 总控台窗口（R-O4-1 同窗）联动裁决。
- **处置（0.1.32）**：**保留**——R-O4-1 账号冷却语义独立为设计裁决（池冷却照常运转）；联动与否归 O5 总控台窗口（重审窗口不变）。代码实证：pools.py 429 重试语义独立在位。
- **处置（0.1.35 Q03）**：**保留+出证完成**——契约测试钉双面：①池 429 零写账号冷却账本（直路同 provider 仍选同 OAuth 账号，test_pools_dataplane::Pool429OAuthNonLinkageTest）；②池 429=请求内动作不写跨请求冷却（401/403/404 才写，同文件语义钉）。O5 窗口联动裁决仍开放。
- **处置（0.1.40 收口，用户工作单）**：**联动落地**——池路径 OAuth 账号 429 → `_oauth_ledger.note_429` 同写口入账（TTL=Retry-After 原值或 5h 缺省），`_cloud_oauth_pick` 未冷却过滤自然跳过刚限流账号；R-O4-1「语义独立」裁决由用户单修订；Q03 非联动钉翻转（Pool429OAuthNonLinkageTest 双测改联动语义，池端点冷却语义不变）。——**收口（0.1.40）**。

## 8. OAuth revoke 窄窗口（O4 Minor）

- **现状**：注销删档的 revoke 为尽力而为（撤销请求与在途刷新竞态存在窄窗口——端点终态拒绝落 expired 可重授权恢复）。
- **影响**：极窄窗口内 token 可能于 revoke 后仍有效至自然过期（服务端侧）。
- **规避**：注销后本地凭据即删（不落盘）；重授权即全量换新。
- **重审窗口**：Codex 端点语义变更时随 O4 面重审。
- **处置（0.1.32）**：**保留**——窄窗口源=服务端撤销/刷新竞态（AF 不可控）；缓解有效（本地凭据即删+重授权全量换新）。代码实证：oauth.py revoke_account 在位。重审窗口（端点语义变更）不变。
- **重审结论（0.1.42 Q06，工作单 39cc T2）**：**维持保留**。代码复核（oauth.py:667-699）：撤销以 refresh_token 优先单发（尽力而为不阻断）→ 在途 access 存活至自然过期为窗口本体；删档原子（_oauth_lock+unlink）、回执掩码、错误文本不透传均实证在位。可选改进（不动并记录缘由）：显式两段撤销（access+refresh 各一调）可压窄窗口，但端点对双 token 撤销语义未契约化、失败时兜底仍=自然过期+重授权，增益不足抵复杂度。重审窗口顺延：provider 撤销端点语义变更/撤销确认 API 可用时。
- **窗口重排（0.1.40 台账刷新）**：→ **v0.1.42（Q05–Q07 访问保护窗口，随 OAuth 面重审）**。

## 9. docker bind-mount v1 口径（**已收口 0.1.47 终审计**）

- **现状**：docker volumes 安全面=写路径校验+发射重检共用 **denylist**（root/socket/运行时 socket/系统目录，realpath 归一，宁可误拒）+ manifest 派生卷强制 ro + TOCTOU 发射时重跑同一 denylist（S3c-2）。
- **已知余项**（O3 评审收编 v3 延窗）：operator-owned allowlist、TOCTOU 真钉（发射重检与打开间微窗）、目录型 socket 暴露、大小写绕过变体。
- **影响**：denylist 形态对已知危险形态拒绝（宁可误拒）；余项为对抗性加固位（非已知可利用路径）。
- **规避**：bind-mount 仅 operator 配置面可写（spec 写路径校验+CAS）。
- **重审窗口**：容器面演进（compose/k8s 谱系）时随 R-O3-7 重审。
- **处置（0.1.32）**：**保留**——denylist v1 口径=宁可误拒的已知形态拒绝；余项为对抗性加固位（非已知可利用路径）。代码实证：engines.py S3b-1/S3c-3 denylist+发射重检在位。重审窗口（容器谱系）不变。
- **窗口重排（0.1.40 台账刷新）**：→ **v0.1.47（Q12+Q14 架构对齐与收官审计窗口）**。
- **收口（0.1.47 Q12/Q14 终审计）**：**已关闭（验证钉落地，语义维持保留口径）**——
  denylist v1 验证钉 `test_bind_mount_denylist.py` 6 例（root/系统目录
  /symlink 逃逸 realpath 归一/socket 文件/运行时 socket 名形/普通目录放行
  +TOCTOU 发射重检同实现+缺路径即拒+保护键面）；余项（operator allowlist/
  目录型 socket/大小写变体）=对抗性加固位，随容器谱系演进（R-O3-7）重审，
  非 0.1.x 交付面。
- **终审计 sweep（0.1.47）**：1→0.1.43 收口、2→0.1.40 收口、3→0.1.44 收口、
  4→核销（0.1.47 复核确认）、5→0.1.46 收口、6→0.1.46 收口、7→0.1.40 收口、
  8→0.1.42 重审维持保留、9→本条收口——九条全数有主。

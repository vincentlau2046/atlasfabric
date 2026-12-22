# 双线并行排期台账 v2（2026-12-15 用户批准版；评审=altasfabric-review 六发现全采纳）

> 用户裁决记录（2026-12-15）：①D1′-D4′ 四裁（见下 P0 节）；②双线并行机制整体
> 批准（P0 契约文档+门禁改造先行）；③路由专项范围照评审建议（可观测升级+N13
> 视觉软偏好；/v1/responses 归后一位）。
> **D1 终裁（2026-12-15，用户于 altasfabric-review session AskUserQuestion 正式
> 裁决，经其转达）**：**拆分先行**——server.py 按域拆分基建 PR 占一个 patch 位
> （=0.1.37），**双线实现自 0.1.38 起步**；时序=P0 契约 docs PR→门禁改造 PR→拆分
> PR→双实现线（与本台账执行序一致）。
> 评审链（用户澄清，2026-12-15）：**两链平行各审一维**——altasfabric-review（本端
> Linux session）=方案**整体层**二次评审；Mac fabric-main=跨端**交接面**终审。
> 不可互相代位、不可互替，双批准=两维度各一票。

## P0（并行成立前提——双线实现 PR 开立前必须合入）

> **验收标准升级（#151 外部审计 ea2c404，2026-12-15）**：P0 各件按下表 G1-G5
> 标准执行；新裁决项 D1-D4（云端专项交付边界/声明模型启停与手填发布/视觉偏好
> 位置权限/联合矩阵长期门禁）**待用户裁决**——未裁时按「未定时的边界」执行。

| # | 件 | 内容 | 主写 | 验收标准（#151 G 表） |
|---|---|---|---|---|
| P0-1=G1 | providers 契约文档 PR | **G1 必填状态表七行**：发现（进程内 candidates 缓存：空/失败/过期/改地址/删除同名重建/重启）·声明（model_specs 入 floor/tag 建 spec/短名与 model_id/别名）·启用（enabled_models 与 provider.enabled 分层）·发布（_merged_model_view 枚举）·直路由（resolve_cloud_model 别名/规范形/floor）·入池（build_runtime_view 云端集合）·可用（连接/列模型/指定推理分列）——逐字段持久化类型/缺省/缺失形态/写入口/读投影/消费者/失败码，**每行链接代码符号与目标用例**；双协议 URL/鉴权/OAuth/寻址/缓存代际/凭据提交边界+responses 预留位；核对 IF OpenAPI 已有字段，AF 原生新增单列 | vince-pc | 每行符号+用例链接；双方同 SHA 签认 |
| P0-2=G2 | impl-lines-gate 分域+协同文档 v2.1（同 PR） | 共享文件唯一写者+豁免记录；四自测案；核对 check-impl-lines.sh 与 impl-lines-gate.sh 双脚本 | vince-pc | 不相交双 PASS/相交 fail 并列路径/draft 计入/豁免保持 |
| P0-3=G3 | server.py 按域拆分 | **仅抽取 cloud_handlers/pools_http，保留入口/锁/错误信封**；符号对照表；共享 URL/快照/契约测试文件写者指派 | vince-pc | 同一合成请求抽取前后状态码/响应体/上游请求/副作用逐字同；动态字段固定时钟或单列差异；**已有缺陷单列，禁止借拆分改语义** |
| P0-4=G4 | e2e 脚本分域 | 保留统一入口+失败传播 | vince-pc | 用例清单比对+注入失败子项验非零退出且无成功末行+正常跑核退出码与 PRODUCT-E2E PASS |
| P0-5=G5 | 联合验收矩阵签认 | U01-U12（#151 cloud.md）双方签认：两线责任+复验时点（U04/U05/U08 双端、U10 vince-pc、U01-U03/U06/U07 Mac） | vince-pc 主稿 | P0 验收看用例定义与基线；功能实现后才验目标结果；后合方 rebase 后跑共享用例+池引用校验 |

### 用户裁决（2026-12-15，四项全裁——来源=本会话用户消息）

| ID | 裁决 | 落地含义 |
|---|---|---|
| D1′ | **同意**推荐：A1-A6 全覆盖分批合入 | Mac 云端专项按批推进；`fix/cloud-face-v1-prefix`（URL 前缀缺陷修）随首批合入 |
| D2′ | **统一配置方式**：模型能力属性（含视觉标签）经**模型发现面**统一管理——自动发现+手动覆盖同面；启用/发布/入池语义按 Mac 推荐分离制（手填明确选择启用、停用同退发布/直路由/池） | floor 语义变更落地；**G1 契约须列存量声明迁移/别名/池引用兼容与回退方案**（禁止自动启用或删除存量）；A4 散乱的 tag/add/AttrsModal 路径收敛为统一面 |
| D3′ | **可调整**：视觉偏好可改位置/首选/回退——R3 保守方案批准 | Q37 T4 按保守方案实施（同优先级+同位置+cloud 槽位内 yes→unknown；V1-V8 逐例） |
| D4′ | **同意**：联合矩阵升长期门禁 | G5 入 P0-1 文档+两线测试；U01-U07 作云端发布阻断项 |

**协调点清单（开立前交换 file-touch 预告；交集文件指派写者=先合方写、后合方
rebase-only，写入双方 PR 正文）**：server.py（P0-3 后消失）、product-e2e.sh
（P0-4 后消失）、providers 契约文档（P0-1 单写口）。

## 双线定义与版本/发布纪律（评审 R4/R5 收编）

- **线 A（Mac）**：云端模型配置完整链路升级 → Q05–Q07 → Q10 →（Q11 协作）；
- **线 B（vince-pc）**：路由专项 0.1.38 起（上）/0.1.39（下）→ Q08 → Q09 → Q12；
- **版本位**：按合入序分配；各线 bump=合入前最后一次 rebase 之后（版本镜像三文件
  +双 CHANGELOG 机械冲突不提前占位）；
- **发布链串行互斥**：对账→tag→publish→三验窗口同时只允许一条链；发版主责=当次
  合入方；发布记录写明回退面（制品级回退不分行——如实记录）；
- **providers 消费红线（R3-②）**：路由线消费 providers 只走既有读口与
  apply_upstream_auth，禁裸 dict 直读——契约测试钉死（Mac schema 升级时路由线
  测试即红，语义竞态可见）；
- **rebase 复验清单**：Mac 合入后含「pool 候选→provider 引用校验」；后合方按新
  head 复验受影响项（现行规则）。

## 完整排期（v3·2026-12-17 用户裁决重排：不规划 0.2.0，明确需求沿 0.1.x 连续顺延）

> 台账校准（2026-12-17）：0.1.38 实际=云端首批（A2/A5/A4-3a/#160）+路由专项上
> Q37 合入序混跑（CHANGELOG 0.1.38 条目以 Q37 为主，A 批摘要缺——历史如实注记
> 不改写）；0.1.39 实际归属=**Q37R** follow-up 锁纪律四面+s5b 计数器鲁棒性
> （#165/#166，d1f4eea）；「路由专项下」Q38 顺延 0.1.40（#167 已合 3332375）。
> 原「终 | 0.2.0」行经用户裁决删除。

| 序 | 版本 | 块 | 主写 | 线 | 状态/评审链 |
|---|---|---|---|---|---|
| 已发 | 0.1.37 | P0-3 server.py 按域拆分基建（D1 终裁占位） | vince-pc | — | 已闭环 |
| 已发 | 0.1.38 | 云端首批（A2 池半边 #159/A5 #162/A4-3a #163/anthropic 工具 #160）+ 路由专项上 Q37 #161 | 双线 | A+B | 已闭环 |
| 已发 | 0.1.39 | **Q37R** follow-up 锁纪律四面 + s5b 计数器鲁棒性（#165/#166） | vince-pc | B | 已闭环 |
| 已发 | 0.1.40 | Q38 responses 直发（#167）+ 云端接入交互闭环（OAuth 轮询闭环 P0/四入口接线/面板重构/Shell 导航对齐）+ 直连单锁快照 + #7 OAuth 429 联动冷却（#168，58fa0dc） | vince-pc | B | **已发布**（tag v0.1.40/Release/publish.yml success/npm latest；RELEASE-PROBE PASS 四态回执 2026-12-17；Mac 双端验收随链） |
| **本块** | **0.1.41** | 旧前端下线 features/* islands/*（A04 尾/A10 债随下线消，工作单 39cc）+ pools_http 剥离 Responses 转换族→responses.py（parity-only）+ **Q38-7 收口**（方案 (a) 实现化：native 非 200 终态原形透传+脱敏信封兜底+Retry-After 透传+记账 direction 枚举钉 v7 列）+ 陈旧 PR 清理（#141/#144/#151 已留痕关闭）+ 台账同步 | vince-pc（下线+剥离+Q38-7+台账）/Mac（3b/3c/3d 后续批次） | A+B | **已发布**（#169 合入 d3a60e8，tag v0.1.41/Release/publish.yml success/npm latest；RELEASE-PROBE PASS 四态 2026-12-17；Mac 双端验收随链） |
| **本块** | **0.1.42** | Q05–Q07 首次接入/访问保护/自助诊断（工作单 39cc 改派 vince-pc）：cmdStart tray 键+引导卡（F08 快建首池/三入口）、鉴权三态重构（F06）+生命周期五点+#8 重审落盘、/admin/diagnostics 只读 7 域+cmdDoctor 合并+诊断卡+故障注入验收 | vince-pc（改派） | B | **已发布**（#170 合入，tag v0.1.42/Release/publish.yml success/npm latest；RELEASE-PROBE PASS 四态 2026-12-17；双机生产随升确认） |
| **本块** | **0.1.43** | Q08 指标可信度与观测增强（工作单 39cc）：totals 真实全局分位（F05-a）/逐日序列端点（#1 收口）/四态区分+双趋势/归属核对呈现（A09）/《指标字典》；**含 v0.1.42-1 修复**（诊断 holder_alive 跨端，候选首项） | vince-pc | B | **已发布**（#171 合入，tag v0.1.43/Release/publish.yml success/npm latest；RELEASE-PROBE PASS 四态 2026-12-17；Mac 双端验收 PASS+pid_alive darwin 实跑核验随链） |
| **本块** | **0.1.44** | Q09 配置生效闭环+契约源+floor 收口（工作单 39cc + 实施中增补 T0）：T0 CloudWorkbench 三高优回归修复（label 误触/discover 真实化+candidates 渲染/VL 三态回补）+ T2a 脱敏导出/diff/快照 CAS 恢复（安全评审穿越修复随链）+ T3 AF 原生域契约源+A02 收口 + T4 floor_models disabled_models（Mac 3b 回执照准，keep 函数边界）+ T1 六态+草稿守卫三动作+SettingsWorkbench 备份恢复卡 | vince-pc | B | **已发布**（#172 合入，tag v0.1.44/Release/publish.yml success/npm latest；RELEASE-PROBE PASS 四态 2026-12-17；双机生产随升确认） |
| **本块** | **0.1.45** | Q10 六工作台打磨+空池删除（工作单 39cc，三版串行第一棒）：空池删除（candidates 清空启用+二次确认+CAS 409 保留抽屉）/剪贴板兜底 F07（统一口三形 verdict，修假报「已复制」）/Drawer 键盘四契约 F11（ui-kit 单点）/六区渲染+防溢出+异常态矩阵（e2e 10 用例×8 project） | vince-pc（**用户改派**：原排期 Mac A 线，预告已发） | B | **已合入打 tag**（PR #173 合入 f22998b，tag v0.1.45；lint 门禁补遗随链） |
| **本块** | **0.1.46** | Q11 性能基线+托盘 #5/#6 收口+A09（工作单 39cc，三版串行第二棒）：perf-baseline.py 七节实测（stdlib-only）+1h soak 发版门禁（8h/24h 命令落报告异步补跑）/托盘真回环慢对端钉+滴流界洞修复（read1）/read_bearer_key 复核钉 | vince-pc | B | **已发布**（#174 合入 9da3034，tag v0.1.46/Release/publish.yml success/npm latest；1h soak GATE PASS RSS Δ0.0/FD Δ0/5xx=0） |
| **本块** | **0.1.47** | Q12+Q14（工作单 39cc，三版串行第三棒）：server.py 三步拆分 config_handlers→security_handlers→engine_handlers（parity-only，4030→2521 行，每步全量 pytest 1729 等值；config_diff 反向导入解除）/ Vitest5+A11 核销 / A07 双根隔离演练测试 / bind-mount denylist 验证钉（#9 收口）/ Q14 文档终审（README 六区+九条 limitations sweep）/ 干净环境首通+卸载演练（抓出 doctor 聚合误告警+ATLASFABRIC_HOME 静默忽略两缺陷随版修复）；**预设裁决落档：时延感知不引入——维持确定性路由内核，本行即记录位**（raw 生成器未纳入本版，仍挂账） | vince-pc | B | **已发布**（#175 合入 15db665，tag v0.1.47/Release/publish.yml success/npm latest；RELEASE-PROBE PASS 四态 ②旁路 2026-12-18；tar 层 sha256 11603a6b…896；遗留注记随 CHANGELOG） |
| **本块** | **0.1.48** | 收口 patch（#177 先行合入）：/admin/diagnostics 损坏域 200 降级（0.1.47 遗留注记收口，诊断面永不 500 对齐契约）+解析项 next_step 补齐+product-quality 台账 Q05–Q14 对齐 | vince-pc | B | **已发布**（#178 合入 988e5c9，tag v0.1.48/Release/publish.yml success/npm latest；RELEASE-PROBE PASS 四态 ②旁路 2026-12-18，tar 层 sha256 2711ac06…50f8；vince-pc 生产随升 0.1.48 全验） |
| **本块** | **0.1.49** | #/cloud UI 精修（#181 先行合入 28be037，工作单 39cc）：模型区精密行列表（.af-model-row 两区 grid）+VL 三态 SVG 胶囊（token+color-mix）+状态过滤条+设置别名幽灵钮+ProviderDetail .af-card+.af-form-grid2+全站控件微质感；既有 testid 全保留、业务语义零变更 | vince-pc | B | **已发布**（#182 合入 f36064b，tag v0.1.49/Release/publish.yml success/npm latest；RELEASE-PROBE PASS 四态 ②旁路 2026-12-18，tar 层 sha256 e9035ccc…f1db；vince-pc 生产随升 0.1.49 全验） |
| **本块** | **0.1.50** | U1 版本诊断（Mac 线，#188/#189 交接）：CLI+console 版本发现/upgrade check/readiness 详情/legacy 回退/离线重启诊断保持；tag v0.1.50@89a1551 随 #188 合入即打 | Mac | A | **已发布**（Release 原件 digest 核对、publish success、RELEASE-PROBE 四态②旁路由 vince-pc 接管三验补录；vince-pc 生产随升 0.1.50 全验） |
| **本块** | **0.1.51** | U2 独立升级执行器（#190，SDD U 包）：任务持久化+双锁+幂等+状态机+drive 监督内核+切换/备份 handler+systemd 薄壳+救援命令+D2 precheck 五例 | vince-pc | B | 进行中（发版位随本 PR） |

## 挂账与随行件索引

- start 无 tray 提示（Mac #149 观察）：→ v0.1.42（Q05–Q07 窗口）；
- ~~#144 SOP 句~~（**核销 0.1.41**）：「必须带 --tray」旧句未见于主干；
  主干现行为已是修正后语义（托盘缺省开启、--no-tray 显式关闭——bin 注释与
  测试钉）；#144 PR 全量内容（升级 SOP runbook）已吸收主干（工作单 39cc T4，
  PR 留痕关闭）；
- known-limitations 终审计（0.1.47 Q14 九条 sweep，全数有主）：#1→0.1.43 收口、
  #2→0.1.40 收口、#3→0.1.44 收口、#4→核销（0.1.47 复核确认）、#5/#6→0.1.46 收口、
  #7→0.1.40 收口、#8→0.1.42 重审维持保留、#9→0.1.47 收口（denylist 验证钉 6 例）；
- raw 生成器：未纳入 0.1.47（工作单三棒外），仍挂账未排期；AF 原生域契约源→0.1.44 已收口（A02）。

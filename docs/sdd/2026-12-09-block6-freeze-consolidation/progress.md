# SDD ledger — plan: 块6 前移·0.1.17 冻结夯实（用户 2026-12-09 裁决：5b 推后，先夯实）

设计状态：**定稿 v2（2026-12-09；Mac 评审通过，F-1..F-8 全采纳已落文）**｜
范围：A09/A10/A11 + B 系夯实项 + **冻结基线逐域对标审计**（用户问询转需求：吸收范围内
逐域对标 8c9f490/池 35aeb10，差异三态挂账——等价/有意差异/缺口）｜版本 0.1.17。

## 工作分解（TDD）

- [x] T1 **冻结基线对标审计（全量）**（2026-12-09，4 域并行审计入 `audit/`：config-lifecycle 126 行 / bridge-packs 94 行 / pools-storage 106 行 / excluded-domains 104 行；IF 侧全程对象级只读，脱敏过检）：
  **三态合计**：等价 42 ｜ 有意差异 33（均有在案裁决出处）｜ 缺口 A 22（去重后）+ B 27。
  **结构发现**：① 池族契约分支 `spec/model-pools-contract`（e3ef158→6e72775）**未并入 IF main**；
  ② AF security 域契约精化已随 T5 快照入仓（AF 侧安全副本落地）；IF 侧源头
  去向：Mac IF 工作树 2026-12-09 复核时已是干净态（精化不在工作树、未在
  spec/model-pools-contract 分支顶点 6e72775 中）——0.1.18+ 回补 IF 主线时
  以 AF 仓 `api-spec/` 快照为唯一事实源（Mac F-3 现状更新）。
  **架构基线**：PR #92（gateway-pool-ux-optimization，D1–D7 定稿）已合入 main
  @ab84cff——0.1.18+ 按 §3 单线序列 O1→O5 推进（T1 的 Q1-Q8 域拆分在 0.1.18
  开线时与 O 块对账归并；5b Docker 发射并入 O3 或先行，届时裁）。
  **A 类（0.1.17 闭合队列，T9）**：
  - 生命周期域（audit/config-lifecycle）：A-ENG1 切换转移表（exclusive→shared 拒绝+先显式 idle）；
    A-ENG2 就绪门判据（TCP 监听→HTTP healthy，ready_timeout 超时走回滚；与 excluded A1 同源合并）；
    A-ENG3 引擎 env 保护键（PATH/HOME/CUDA_VISIBLE_DEVICES 等拒绝覆盖）；
    A-ENG4 启动早期退出无检测+StartFailed 缺日志尾。
  - 桥域（audit/bridge-packs A-1..A-11）：A-B1 云转发显式 UA（IF 实证 CDN 封禁缓解）；
    A-B2 传输超时传导（remaining→socket 超时+post-commit idle 解耦，替换固定 610s）；
    A-B3 直路云 429/5xx 重试+指数退避（**待小裁决**：收口或并入池语义转有意差异）；
    A-B4 Retry-After HTTP-date 形+0..3600 钳制；A-B5 池 incompatible 信号接线
    （400 体 error.code→切候选不冷却，R4 已设计未接线）；A-B6 计账 tokens 口径
    （Anthropic tokens_in=含 cache_read+cache_creation 总量，跨协议统一）；
    A-B7 SSE usage 按字段 max-not-sum/零值不覆盖；A-B8 TTFT=首个内容 delta（IF v6.1 同构）；
    A-B9 admit 平台维落地（B5-14 平台分化收口）；A-B10 admit 参数门分能力型+默认/区间对齐；
    A-B11 云 anthropic base 双约定（尾 /v1、裸 base）。
  - 池/存储域（audit/pools-storage）：A-PS1 池 select/unknown_pool 双协议错误信封；
    A-PS2 池 503 补 Retry-After:10（核对 no_compatible_target 400/503 归位）；
    A-PS3 请求账 model 列（逻辑池名→物理目标+provider，**待小裁决**）；
    A-PS4 池 openai 直通 SSE 注入 include_usage（usage 记 0 修复）；
    A-PS5 upgrade.MANAGED_STORES 补 config/pools.json（回退混代修复）；
    A-PS6 max_attempts<候选数 自动扩展+告警（fabric-max 事故同构）。
  **B 类 0.1.18+ 队列**（按域拆分，excluded-domains §队列 + bridge-packs §B + 各域 B 行）：
  Q1 生命周期等价收口残余 → Q2 Docker 残余（5b 挂起稿续做）→ Q3 vllm·sglang 包化（L1 依赖）→
  Q4 ComfyUI（真机 I1）→ Q5 asr·tts → Q6 观测与 GPU 治理（纯软件先行）→ Q7 发现/长任务 →
  Q8 调优/benchmarks（只留方法学）；桥 B 队列（限流/responses 桥/净化/缓存/CORS/自定义包/
  包升级/隔离维）随域并入。
- [x] T2 **A10 测试隔离**（F-5 口径）：`src/test-setup.ts` 全局 afterEach 复位
  （cleanup + restoreAllMocks + unstubAllGlobals + useRealTimers，63 自清理文件不动）；
  探针 `src/test-isolation.probe.test.ts` TDD RED（3 败=残留实证）→GREEN（4/4）；
  三轮全链绿门实测：console 612/612 ×3 连跑 + lint 0 + gateway 738+10 subtests
  （验收门 vince-pc 侧已过，PR CI 回填待合入前）
- [x] T3 **回归前移**（@4ccfcae；F-4 前置已闭合）：块1–5a 回归矩阵进 CI 常驻。实测与落点：
  ① e2e TGZ 缺省随 packages/product/package.json 动态取版（0.1.6 钉死修复）；
  ② 时长预算实测 **47 步 / wall clock 30.9s**（0.1.16 候选制品，隔离根）——预算可行；
  ③ ci.yml 增 `product-e2e` job（checkout→setup-node→npm ci→build-product→e2e，
  timeout 15min）；④ A08 矩阵补齐格：并发切换只启动一次（T5ConcurrencyPinTest，
  回归钉 15/15，gateway 全量后台复验中）
- [x] T4 **双端同制品回退演练**（2026-12-09 vince-pc，PASS=17/0）：已发布制品
  npm pack 双版（sha256 与发布记录一致：0.1.16=7adb298f…b400f、
  0.1.15=439b18e2…60c2）→ 双隔离 prefix 安装 → 0.1.16 首建（管理面写入+数据面
  钉）→ **0.1.15 回退**：旧版读 0.1.16 状态目录（revision 同代无重置、profile
  可读）、数据面转发命中（stub 计数 1→2）、管理面 CAS 写递增 → 前滚 0.1.16
  读回 0.1.15 写入（状态双向穿越）；隔离 mktemp 根、显式 @0.1.15（F-8 全守）
- [x] T5 **A09 夯实**（@f015837）：去「相邻 IF」依赖三件套全落：① 快照
  `api-spec/`（IF 契约分支 spec/model-pools-contract 顶点 6e72775 + AF 实装精化
  4 处；**发现**：池族契约分支未并入 IF main、AF 精化只存在于 Mac IF 工作树未提交
  态——T1 审计挂账）② `gen:api` 改读仓内快照，再生与提交版 schema.ts 逐字节一致
  （SCHEMA_IDENTICAL 实证）③ ci.yml api-contract drift check（再生后
  `git diff --exit-code`）
- [x] T6 **A11 依赖审计**（2026-12-09 vince-pc）：生产依赖 **0 漏洞**（console/
  atlasfabric/gateway 三包 `--omit=dev` 全绿；本地镜像无 audit 端点，对官方
  registry 只读复查）。dev 链 **3 条**（vitest ^3.0.0 依赖链：@vitest/mocker
  moderate GHSA-82fw-gwwq-j7x9/GHSA-qxg6-89mg-rqv8 + tinypool critical×2
  GHSA-5gmw-xhrv-c9v3/GHSA-85c8-ppgw-ccpr）：**豁免**——dev-only 不进生产制品，
  RCE gadget 需本地恶意 worker options 注入面；唯一修复 = vitest@5.1.2（breaking），
  0.1.17 不夹带升级——**挂 0.1.18+ 队列（vitest 5 升级专项，带三轮绿门）**
- [x] T7 **能力包+本地推理文档收口**（@65ffee7）：就绪三态/不重启/漂移/安装桥语义
  写入 config-reference（用户可见面）；5a 边界用例补齐**拆出归 T3**（F-7）
- [x] T9 **A 类等价性回归收口（T1 产出→0.1.17 实施主体）**：22 项全闭合（五组 +
  收口修复，@8cebcf2..a5a2f58 + 收口 commit）——
  1. **观测计账组 ✅（@116df9c/c70cfad/d237218/a58164a）**：A-B6（Anthropic tokens_in
     =input+cache_read+cache_creation，cache_creation 不再丢）/A-B7（_merge_usage
     按字段 max-not-sum、零值不覆盖）/A-B8（TTFT=首个内容 delta，IF v6.1 同构，
     server 4 处 mark_first_byte 移除）/A-PS4（池 openai 流式 setdefault 注入
     include_usage）；全量 **757+10 绿**；scanner 只读旁路字节零改动钉保持
  2. **池转发语义组 ✅（@dafaaef/49c9a9d/f6491c7/2a278c3/bbf1ad7/e79b3f4/9223ac3/
     c1632c4）**：A-B2（remaining→socket 超时+post-commit idle=300 解耦）/A-B4
     （Retry-After HTTP-date+0..3600 钳制；**安全评审处置 @9223ac3**：超限不折
     None 防同目标 10s 重打，inf/nan 拒）/A-B5（400 能力不匹配→切候选不冷却，
     R4 接线）/A-B11（云 anthropic base 双约定）/A-PS1/PS2（双协议错误信封+
     503 Retry-After:10+no_compatible_target 归 400）/A-PS6（max_attempts 自动
     扩展+诊断事件；校验器落 config.py——audit A-6 明示，超清单一项已认）；
     全量 **790+10 绿**；e2e 邻接面自查零影响
  3. **生命周期组 ✅（@dfcd2c5/8573ba0）**：A-ENG3（launch.env 保护键 400 列拒绝键，
     IF 六键+NPU+LD_ 前缀）/A-ENG1（exclusive→shared/none 409 invalid_gpu_transition
     指引先 idle）/A-ENG2（就绪门 probe healthy 超时走回滚；**stub 契约扩展**
     unhealthy mode——监听但不 200，既有 mode 语义不动）/A-ENG4（秒退 StartFailed
     带日志尾 20 行/2000 字符）；全量 **803+10 绿**；e2e 47 步实跑 PASS（vince-pc
     复验，非仅静态自查）；并发钉不受影响
  4. **准入组 ✅（@0c1614b/065ed64）**：A-B10（参数门仅 llm/vl、默认 4B 可达
     [1,65536]）/A-B9（platforms 白名单三态判定 + detect_platform 真实探测，
     无声明降级放行+告警——B5-14 处置；**安全评审 3 项处置 @065ed64**：
     peak_memory_mb 必填 fail-closed、内存门 available=total−reserved、HTTP 级
     409 先于任何 state 写入）；全量 **837+10 绿** + e2e 实跑 PASS；
     邻接待办：console PacksPanel 客户端区间随 O5 对齐
  5. **杂项组 ✅（@8cebcf2/d0e643d/4fb7493/1a3a421/7812664/446ed04/0129ebf，
     vince-pc）**：A-PS5（MANAGED_STORES 补 config/pools.json——备份清单/
     回退回填/混代防三面）/A-PS3（R-T9-2 请求账 model 列物理目标：云候选
     provider/model_id、local=model_name、pool_unavailable 回落逻辑名（IF
     _send_pool_error_* 同构）；e2e 30a 断言随行，物理落点可见语义保持）/
     A-ENG5（excluded A-2：spec 可选 health_url 覆盖探活端点——IF 覆盖语义
     （cfg.health_url or 默认集），有则只探它；**安全评审 2 MEDIUM 处置
     @1a3a421**：request-target 合法性完整校验（空格/控制字符/未编码非
     ASCII 写入前 400）+ 探测期残错映射非就绪不逃逸回滚、重定向拒随
     （3xx=非就绪）、探测绝对截止=ready_timeout 剩余预算（探针不拖穿
     启动预算））/A-B1（云出站显式 UA——直路云分支+池云候选，
     CLOUD_USER_AGENT=atlasfabric-gateway/<ver> 不含主机信息；本地/引擎/
     upstream 直路不带，IF local 分支无 UA 同构，回执在案）/A-B3（R-T9-1
     直路云同目标重试：终集 429/502/503 + connect 失败 3 次 0.5/1/2s；
     Retry-After 复用池侧钳制语义；**安全评审四轮 3+5+6+5 MEDIUM 一套语义
     @0129ebf，面已冻结**：pre-response 截止窗+MAX_RETRY_WAIT_S 双线装不
     下即透传、弃响应不读直接关并清引用、重试集=connect 零发送唯一、
     deadline 逐阻塞操作 enforce+可取消 watchdog 贯穿 connect/send/headers
     （渐进式头交付到点关连）+迟到处期响应头切 idle 前拒绝+退避前查线
     +idle 仅 200 启用、无保留响应落 upstream_retry_exhausted 有界错误、
     终态 429 双写路径保留规范形 Retry-After（单头/date 文法单独校验/拒
     控制字符与折叠/整数解析无溢出/超上限有效值与畸形两态分立/date 不换
     算秒数）、终态桥接错误体 64KB+5s 双限（prospective append+可取消
     watchdog）有界信封、关前快照元数据+原地清 accumulator+跳过 usage
     parse、逐尝试异常环记账、MSG_PEEK EOF 不作取消信号）；全量
     **876+10 绿**；e2e 实跑 PASS
  **收口修复（vince-pc 终态独立复核，挂起队列 34 项裁决）**：① Retry-After
  文法精化——`1*DIGIT` 任意精度 int（天文数字串不再经 float 溢出折 None 的
  fail-open 回归），`inf`/`1e400` 类非文法字面量=畸形 None（RED→GREEN，
  test_pools_dataplane.ParseRetryAfterOverflowTest）；② proxy watchdog cancel
  外层 finally 统一保证（connect/send 失败路径不再滞留 timer 至到点空触发；
  ForwardWatchdogCancelCoverageTest）；残留挂账：watchdog 线程形态的传输层
  深度问题（DNS 无界、跨线程收口竞态余量）**转 0.1.18 Q6 评估**（终态裁定：
  有界无害、非阻断）。
- [x] T8 版本位 0.1.17 三镜像 + 双 CHANGELOG + e2e 回归（@37d84c5；0.1.17 候选制品 e2e 47 步 PASS，sha256 2c441278…1f5d；版本镜像测试绿）

## Rulings（用户 12-09 追加裁决）

- B6-4（真机排第二）: 0.1.17 夯实块完成后即走真机窗口（第二优先级）；
  **M1：Mac 卡常备有效，Mac 端自行处理**（不再等用户逐次开窗）；
  **L1：仍须 Linux 训练卡协调交卡**（vince-pc 执行 + Mac 复核，流程不变）。
- B6-5（0.2.x 不开 → 范围回收）: 原排除项（ComfyUI/框架引擎适配器/vllm/sglang/
  asr/tts 包化等）**全部回到 0.1.x**——T1 对标审计扩为全量，缺口按域拆入后续
  patch 队列（0.1.18+，逐块评审实施）；12-08「暂不规划 0.2.x」裁决继续成立。
- B6-6（ComfyUI 延期解除）: 12-08 ComfyUI 延期裁决由本条覆盖——按 T1 审计结果
  排入 patch 队列（真机 I1 图像窗口届时另约）。

## Rulings（实施期，2026-12-09）

- R-T9-1（A-B3 直路云重试）: **收口对齐 IF**——直路云分支补同目标重试+指数退避
  （3 次 0.5/1/2s，429/5xx/连接错；IF forwarder.py:427-467 同构）。理由：IF 实证
  云入口 429/5xx 真实发生且退避有效；§1.1 只裁过「不改投第二目标」，同目标重试
  与之不冲突。代价：直路延迟上限 +3.5s（仅故障窗）。
- R-T9-2（A-PS3 请求账 model 列）: **对齐基线**——池转发请求账 model 列记
  物理目标+provider 形态（IF 同构），池名保留在既有池字段。理由：by_model 聚合
  与冷却归因需要物理目标；逻辑池名抽象属查询层职责。代价：请求账消费方读数
  变化（CHANGELOG 注明）。
- R-T9-3（A-B11 闭合面扩展）: cloud.py:353 云探针与直路/池路径同病（裸 base
  无条件拼 /messages；组2 上报、audit 未列）——**并入 A-B11 闭合**（@本块 commit），
  两例 RED→GREEN（裸 base→/v1/messages、尾 /v1 防双前缀）。
- R-T9-1 精化（六波裁决 + 七波保守收窄，随 A-B3 @0129ebf）：直路云重试
  态终集 = **429/502/503 + connect 阶段失败**——429=准入拒绝（业务未启动）、
  502/503=网关/基础设施连接级拒绝；500/504 及其他 5xx = 应用中途失败/
  后端超时信号，不作为「未执行」证明，不重试（本面为计费型推理请求，
  重试依据=状态语义构成「未执行」证据；0.1.17 无 provider 幂等键，引入
  前不重开 504）。池路径动作表不变（其 suppress 契约本就不重放）。

## Rulings（草案期）

- B6-1：5b 推后挂起（PR #90 关闭保留设计稿；B5-14 平台分化修正持续有效）
- B6-2：~~冻结对标范围=吸收范围内；ComfyUI/vllm 等包化/框架适配器不参与等价宣称~~
  **已被 B6-5/B6-6 取代（2026-12-09 用户裁决；F-2 消矛盾，现行口径以 B6-5 为准）**
- B6-3：对标报告为「活文档」——后续块沿用其框架增量更新

## 评审处置（Mac fabric-main @ origin/main e4987a3，2026-12-09）

F-1..F-4 Important + F-5..F-7 Minor 全采纳，逐条落入 T1/T2/T3/T4/T5/T7 条目与
B6-2 标注；F-8 记账入 T4 执行约束。评审确认的事实基线（已对码）：config-reference
9 节无三态/漂移字样（T7 范围真实）；product-e2e 无 docker/nvidia/sudo 依赖（T3
可行）；packs.read_state 宽容降级 + 配置域 revision/digest CAS（T4 回退面可行）；
package.json:18 硬编码相对 IF 路径（T5 前提真实）。实施期 Mac 盯三条：T1 不越
IF 红线（对象级只读）、T2 按 test-setup 全局复位做、T5 必带 CI 漂移检测。

## 发版收口（0.1.17，2026-12-10）

- 终审：Mac 全分支通过（评论 7568002583 @b1b93ba）+ CI 回填补录（7572056706）；
  合入前置①并 main ab84cff（198a180，零冲突）→ 新 SHA 四门全绿（af-mainline/
  impl-line-gate/product-e2e/test-build；native-start 502 未复现，flake 定谳）
- 合入：PR #91 → main @ 96d3107；验收 tgz 自 main 顶构建
  **sha256 2c4412782d8ae915a56f66bef154361f5aad9ea698855e3f5386b4b656d51f5d**
  （与 T8 候选制品逐字节同——确定性构建实证）
- 双端同制品验收：Mac 独立构建全件 sha 逐字节同（tar 层兜底同过）accept
  （jobs/pr91-96d3107-artifact-accept + inbox artifact-received）
- tag v0.1.17 @ 96d3107 → Release（tgz+sha256 资产）→ publish.yml
  （run 48461396952 ✅）→ **三验全过**（integrity=验收原件 sha512 逐字符一致 /
  provenance SLSA v1 / dist-tags.latest=0.1.17；可见性窗≈0）
- 流程裁决沉淀：发布后三验由发版主责端独自完成，不等对端（用户 2026-12-10）
- 运维注记：本次 ping/监视机制曾三处失效——①监视器 since 时区口径错误漏过已落
  PR 的终审结论 ②未按 §8.5 先查 jobs/ 终态而重复派发（Mac 按 §8.5 去重未受扰）
  ③派发 head SHA 笔误（37d84c5→b1b93ba）。教训：断链重连第一步必查对端 jobs/
  终态与 PR 全量评论（无 since 过滤）
- 协作断链说明：Mac 离线 7h+ 期间 vince-pc 依授权完成发布链（用户「CI 双绿后
  继续发布链」「验收回执来了就继续 tag 和 publish」两级明示）

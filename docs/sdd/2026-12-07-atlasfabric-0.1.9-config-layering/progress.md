# SDD ledger — plan: docs/superpowers/plans/2026-12-07-atlasfabric-0.1.9-config-layering.md

- 执行端：vince-pc（用户 2026-12-07 晚裁决：0.1.10 引擎交付退场、主线由 vince-pc 接手；Mac 配合经 ssh homemac + claude -p 直连）
- BASE：3180a71（main，#66 合入后）；分支 docs/018-config-layering 已 rebase 至该基点，4 个 docs 提交重写为 9074c84/14a808d/8fe1375 + 勘误 d5e2948（文件名/标题 0.1.8→0.1.9 + 编号来龙去脉注记）
- Ruling（编号）：本块发布号 = npm 0.1.9（合入序定版本；0.1.8=数据面收尾已发布；引擎交付块经用户裁决退场，#64 v2 编号映射作废）——成本：若引擎交付后续复活须重排号，以合入序为准再裁。
- Ruling（评审路径）：计划作者=Mac（设计权威端），三批用户裁决逐字在案且 Mac 交出评论明示「用户已裁决…实施」；按用户「接手即推进」指示不再等额外 fabric-reviewer 轮次，终审 fresh-context 全分支评审照旧（0.1.8 先例）——成本：计划级缺陷若漏网将由终审兜底，届时修复成本高于事前评审。
- Ruling（发布授权）：按计划全局约束「发布无需当次授权（授权边界修正 2026-12-07）：npm publish 按发布链纪律自动执行；升级两端生产实例须审批」执行——取代早前「发布须用户批准」红线（用户自订修正）。
- Pre-flight 接口盘点：Task 1 产出 schema（profiles/bindings/ingress + 迁移 + unbound 装载）被 Task 2（判定序消费 binding/ingress）、Task 3（credential_ref 写 secrets）、Task 4（导入产 profile+binding+ingress）、Task 5（health 按上游 id）、Task 8（模板同 schema）消费——单一生产者多消费者，冲突面 = schema 字段定稿一次性锁定；Task 2 依赖 Task 1 的 anthropic_base_url/ingress 字段名；Task 8 显式依赖 Task 1 定稿（计划已注明顺序）。无交叉冲突。
- Task 1 Ruling: 迁移即写 secrets（secrets/upstreams/<id> 0600），Task 3 范围收缩为 keys.json 值外移 + admin 写路径 + 导出无明文断言——迁移若不落 secrets，明文仍留旧文件，迁移不完整——错则旧明文残留、回滚/前滚语义含混。
- Task 1 Ruling: 回滚 = .bak 改名字节保真恢复，不做明文镜像；.bak 改名后旧数据不参与（迁移后删 bindings 不复活），防旧数据覆盖新 profiles——错则用户改配置后被静默回滚。
- Task 1 Ruling: profile id 须单段安全字符（config.profile_id_valid）；迁移对不安全旧 id 派生 u-<sha256[:16]> 并在 note 留痕原 id——错则 admin/导入/记账按 id 对账断链。
- Task 1 Ruling: /admin/upstreams 退役（404）；控制台调用方本分支内暂坏，Task 6 收敛（单 PR 分期边界，vitest mock 不受影响）——错则 PR 期间控制台路由页不可用（已知接受）。
- Task 1 Ruling: 崩溃窗口语义：旧 upstreams.json 在且 (profiles,bindings) 不全在 → 重切分；.bak 改名后旧文件不参与——错则半写状态卡死或重复迁移。
- Task 1 Ruling: profiles/bindings 未知字段 fail-closed 拒收（400 invalid_config）——分层 schema 是契约，静默丢弃造成配置漂移错觉——错则拼错字段静默失效。
- Task 1 Ruling: secrets 缺失时路由继续（api_key=""），不因凭据缺失拒路由——与 0.1.7 空串行为一致——错则凭据文件丢失引发全量 no_route。
- Task 1 Ruling: e2e 明文密钥不经 HTTP——product-e2e.sh 直接写 secrets/upstreams/<id>（0600），与迁移/导入写路径同语义；9 处 /admin/upstreams 全改 profiles+bindings 端点对——错则 e2e 与真实写路径脱节。
- Task 1 Ruling: 记账行 read-after-write 时序——成功路径 _record 在响应 flush 之后（既有产品语义，与 0.1.7 相同；e2e 33/33 从未触雷），满载下测试可抢先于 sqlite commit；三处 _latest_row 改有界轮询（2s，行真缺失仍 fail），产品序不动（test_bridge_http 第三类本有同款先例注释）——错则 2s 窗口内仍不出现即为真回归，轮询不吞。
Task 1: complete (commits ef816f4..9076592, tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q' → 472 passed, 2 subtests passed in 167.34s (0:02:47))
- Task 1 Ruling（安全评审 triage，后台自动评审 10 项裁决）：#6 脱敏集与可路由性解耦（修）、#1 导入冲突按派生 pid 对账（修）、#8 大小写歧义 id 三写路径拒收（修）；#2/#6-atomic 导入双 CAS 非原子接受——写序 secrets→profiles→bindings 已 fail-safe（secret 失败先于引用，binding 失败留 unbound 不路由），世代staging 架构变更不入本版——错则短暂空键窗口，健康面可见、重试自愈；#3 静默重启用不成立——既有条目 _prof 原样回写（enabled/ingress 保留），新条目无可"重启用"之物；#7 secrets 路径遍历不可达——ref 逐段正则（.. 与绝对路径无法成段、≤3 段、≤200 字符），no-follow/不透明句柄超出本地威胁模型（能种 symlink 者已拥有数据目录）；#9 迁移不取锁接受——锁在读路径会阻断运行中网关的只读 CLI，迁移幂等原子且崩溃窗口有测试钉住；#10 回滚快照不含 secrets 世代——顺延 Task 3（A2 凭据外移）整体收编 secrets 域入 manifest；#4/#5（双端点直通/ingress 门）= Task 2 本体，随后实施。
2026-12-08 机制 v2 生效首动作（Mac fabric-main 通知 C4 执行；WIP 推送 + ledger 入仓 + 认领块更新）：
- 分支 docs/018-config-layering 推送 origin：顶点 **385cea5**（`--force-with-lease`，1da5915 → 385cea5）。origin 旧链 64f6afc/8772d82/5c169c1/1da5915 为 2026-12-07 接手时 rebase 前的 docs 提交（重写为 821cd96/9074c84/14a808d/8fe1375 + 勘误 d5e2948），本次推送前已核验内容无损（旧链仅触计划文档一文件，其内容完整在位）；rebase 记录按 v2 §1 落 PR #62 评论。基点 3180a71 = main 顶点（#66 合入后）。
- ledger 入仓（v2 §3）：本文件正典位置 = `docs/sdd/2026-12-07-atlasfabric-0.1.9-config-layering/progress.md`，随分支走；`.superpowers/` 原副本移除（scratch 易失，跨机交接只认仓内）。
- PR #62 认领块更新为 v2 格式：`owner: vince-pc | block: config-layering | base: 3180a71`；旧「协作字段」块整块收编进正文（版本策略 0.1.8→0.1.9 按编号勘误；发布授权约束按上方 Ruling（发布授权）同步）；PR 转 draft（Task 2 起续办；draft 计入单线，§1）。
- 状态：Task 1 complete（上行，472 passed + 安全评审三修 385cea5）；下一 Task 2（A1b 统一 anthropic 接入语义：三分支同判定序、ingress=false 显式 404、双端点直通、OpenAI-only 桥接）。
- 24h 失联出口（v2 §4）对齐确认（第二轮 C3，无异议）：机器只做单线判定、绝不超时接管（§1/§7）；§4 出口为接手方 PR 评论公开宣告的人工/agent 动作，可审计，受 §1 用户裁决最高位随时推翻，守方恢复活动后争议交用户裁决。
- Task 2 Ruling: 判定序 1 gate 只认显式声明——`ingress.anthropic is False` 才拒（缺字段/缺 ingress 对象 = 接纳），与引擎分支「无 ingress 声明 → gate 跳过」同哲学——错则迁移残留或手写 profile 缺 ingress 时被误拒路由。
- Task 2 Ruling: 云分支 native 直通保留 0.1.7 语义——转发体重序列化且 model 改写为 provider 全名（别名/短名→全名；「0.1.7 契约不变」指端点/头/不转换语义，不改既有 model 改写）；桥接仅作 openai-only 兜底新增——错则与既有云行为漂移。
- Task 2 Ruling: 云发现能力行 anthropic 恒 True（URL 推导废止）——OpenAI-only provider 经桥也可服务 /v1/messages；native/bridge 模式区分归 B 节 preview（Task 4）——错则控制台把可桥接 provider 显示为不支持 anthropic。
- Task 2 Ruling: 派生标志 anthropic_native 保留于 read_effective_upstreams 输出（Task 1 测试钉住「= anthropic_base_url 存在」），路由判定改按 anthropic_base_url 端点存在性，不再读该标志——错则仅冗余字段，无行为影响。
- Task 2 Ruling: 云测试复用 bridge 测试的 BodyStub/_SSE_STREAM（import 而非复制）；_StubUpstream.seen_path 为类属性跨用例累积，断言只取本用例请求后的 [-1]——错则用例间顺序耦合，已按即刻断言规避。
Task 2: complete (commits b2a514a..2d4b46b, tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q' → 483 passed, 2 subtests passed in 173.59s (0:02:53))
- Task 3 Ruling: keys 条目形 = {id, ref, key_digest(sha256[:16]), name/created_at/expires_at/enabled 原样}；输入契约不变（PUT 仍收明文 key，服务端外移），落盘/GET/状态面零明文——错则管理面泄漏（0.1.7 GET 曾含明文域，此为 A2 意图内契约变更）。
- Task 3 Ruling: keys 迁移写序 = secrets → .bak 字节复制（不覆盖已有 .bak）→ 原子改写原路径；与 upstreams 迁移差异：新形态占原路径，故 .bak 用复制而非改名——错则中断窗口丢 keys（幂等重跑收敛，测试钉）。
- Task 3 Ruling: 大小写歧义拒收覆盖 keys PUT（评审 #8 收口；security 发卡 id 为 token_hex 天然免检）；全量替换清理孤儿 secrets/keys 槽位——错则 darwin 不区分大小写 FS 共槽 / 明文残留累积。
- Task 3 Ruling: 快照收编（评审 #10 顺延闭环）：secrets/ 逐文件动态入代（静态表不可枚举动态槽位）+ restore 混代对账（目标多出的 secrets 文件移除）+ config/keys.json.bak 入 MANAGED_STORES——错则回滚代凭据混代或丢回滚材料。
- Task 3 Ruling: 旧形内联 key 字段读路径保留回落（config.key_value：ref 优先、缺 ref 回落 key）——迁移前读/迁移中断窗口不炸；测试直写 config.write_keys 的旧形种子照常工作。
- Task 3 验证：product e2e 33 PASS（含 28b 打包态回滚演练——restore 现按 secrets 世代对账）；tarball sha256 6458dfa9。
Task 3: complete (commits 690c038..08e1d97, tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q' → 494 passed, 2 subtests passed in 175.67s (0:02:55))

2026-12-08 安全评审 triage #2（后台自动评审对 Task 2+3 已推代码 10 项；RED→GREEN 各一，套件 494→506 passed）：
- 修 #1（HIGH）：PUT /admin/keys 改「keys.json CAS 先行、secrets 落盘在后」——409 路径零副作用，被拒请求不得轮换活跃凭据（原实现 409 时槽位已被新值覆盖）；CAS 后写中断 → 新值缺失/旧值仍在（fail-closed，重试收敛）。
- 修 #2：_known_secrets 四源独立 try + 失败时并入上一集（只增不减）——单一配置源失败不得整替换上一全量集（cloud secret 借审计行 model 漏出即泄露）；测试场景经两轮修正（profiles/engines 损坏会炸请求路径本身，唯一不炸路径的损毁源 = cloud secrets 文件→同名目录）。
- 修 #3：GET /admin/keys 不再出 key_digest（值的 sha256 前缀）——admin 无鉴权（回环裁定）下不给本地进程离线猜测 oracle；盘上保留供对账，console 未用此字段（已核）。
- 修 #4：revoke 即清明文槽位（kid 过 secret_ref_valid 再拼路径，防 unlink 穿越）——残留不构成鉴权面，全量替换兜底。
- 修 #5（HIGH）：restore 先整体验证后落笔——manifest 成员名越界（secrets/../../…）fail-closed 拒绝 + 在册成员文件在位预检；中途失败不得留下部分恢复。
- 修 #6：新格式 manifest 的 secrets 清单缺失 ≠ 空清单——备份 secrets/ 有文件而清单零 secrets 成员 → 清单疑似损坏，fail-closed。
- 修 #7：凭据命名空间隔离——profiles PUT credential_ref 必须 null 或 upstreams/ 域（keys/ 是网关鉴权域）；importer._write_af_upstreams 对既有 keys/ 引用消毒改写 upstreams/<pid>。
- 修 #8：keys id 收紧单安全段（profile_id_valid）——越界 id 400（原借 write_secret ConfigError 变 500），杜绝嵌套/穿越槽位。
- 修 #9：明文回滚件 0600 起步——keys 迁移 .bak 用 O_EXCL 创建（原 copy2 继承源 mode，旧代 0644 文件成 0644 明文副本）；upstreams 迁移 os.replace 后补 chmod。
- 修 #10：__main__ 启动序 = 先取 gateway.lock 再 load_root（凭据迁移在独占锁内执行）；config 坏退出前释放锁。
- Ruling（安全评审 #1 发卡侧不改）：_security_append_key 保持「先写 secret 后 CAS 追加」——CAS 失败仅留无引用孤儿槽位（无害，全量替换清理）；若反转则 CAS 成功后写 secret 失败 → 在册条目缺槽位（鉴权 fail-closed 且恢复不显然）——错则发卡窗口可用性问题，无泄露面。
- 实现期自查修复：_known_secrets 嵌套闭包内 `s |=` 误成局部绑定（UnboundLocalError 被源 try 吞掉，engines/cloud 源从不贡献）→ 改 s.update()；由新测试首断言失败暴露。
Security-triage: complete (commits 4c24919..5fca4dc, tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q' → 506 passed, 2 subtests passed in 182.27s (0:03:02))

## 2026-12-08 Task 4（B 导入分类：引擎条目默认禁用/来源标注/anthropic 接入声明随导入落值）
- 分类判据（实测 IF ~/.inferfabric/cloud_provider.yaml 经 ssh 只读核对）：openai_base host 为回环（127.* / localhost / ::1）的 provider = IF 本机引擎适配端（如 opencodex → 127.0.0.1:10100/v1），导入默认 enabled:false；非回环 = 云 relay 正常启用。判据错向成本：把经本机转发才可达的云供应商误判为引擎 → 默认禁用（安全方向，管理员 UI 一键启用）；反向（引擎误判云默认启用）→ 目标机黑洞路由，故判据取「回环才禁用」窄化。
- Ruling: source_host 为操作者声明而非快照派生——IF 快照无主机名标记，apply body 传入（HTTP 校验 ≤100 字符且无控制字符，否则 400），仅烘进引擎条目 note；错则 note 误导（纯标注，无功能影响）。
- Ruling: noop 快路径 skipped 由 [] 改为全部记录名（内容均已在位故全部跳过）——重导前管理员改过 enabled 的条目必须以 skipped 上报且不重写（_record_equal 只比 base/api_key/models，admin 字段不进内容模型）；既有 noop 测试只断言 status，无消费者依赖 skipped==[]。
- anthropic 接入声明落值：源带 anthropic_base 的新条目落双端点 binding（_af_base_url 剥离 /v1，AF 约定 base 不带版本段）；preview 逐条展示 category / enabled（候选默认）/ ingress_anthropic（声明恒 true，与 0.1.7 一致）/ anthropic_mode（passthrough=双端点直通，bridge=OpenAI-only 桥接）/ anthropic_base_url（脱敏原值）。
- anthropic_base 非 http(s) URL → invalid 条目（fail-closed 不静默丢字段）。
- 既有条目回写不变（_prof/_bnd 保真，source anthropic_base 不覆盖既有 binding 双端点 URL）。
Task 4: complete (commits 335e817..a9c8978, tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q' → 512 passed, 2 subtests passed in 181.64s (0:03:01))

## 2026-12-08 安全评审 triage #3（Task 4 提交的自动评审，5 项）
- 修 #1（HIGH）：回环判定补数值缩写/映射形——inet_aton（十进制 2130706433、hex 0x7f.*、缺省 octet）+ ipaddress（含 ::ffff:127.x 的 ipv4_mapped）+ *.localhost + 尾点归一；只认 "127." 字面前缀时伪装成云的回环端点会默认启用（串机黑洞，本特性要根治的问题面本身）。
- 修 #3：userinfo（user:pass@）绝不落 bindings.json——_af_base_url 重建 URL 剥凭据（openai/anthropic 同规则，鉴权值唯一归 secrets/<ref>）；畸形 URL（urlsplit 失败）进 invalid 清单拒写，_redact_base 解析失败回 "" 不回显原文（凭据明文不进配置文件红线）。
- 修 #4：源声明的 anthropic 目的地计入内容等价（_record_equal +anth_base）——变了就是冲突（需 overwrite）/noop 失效，不得静默沿用旧落点；源未声明不比较（不推翻管理员后加的双端点，0.1.8 幂等语义保持）。
- 修 #5：source_host 在 importer 层自验（≤100 字符无控制字符）——HTTP 层之外的直接库调用方同受约束（深度防御；值仅进 note，非注入面）。
- Ruling（#2 不改，设计已覆盖）：双端点激活的显式批准 = preview（逐条展示 openai/anthropic 两落点脱敏值 + 直通/桥接模式）→ expected_fingerprint 绑定快照 → confirmed=true apply；再要求独立批准记录是同一确认的双门票。连接时本地目的地策略不引入：目标机回环上游是引擎特性的正身（管理员显式启用即 opt-in，note 已标注源机回环），一刀切阻断即毁掉引擎导入。
- 验证：test_reimport_detects_changed_anthropic_destination 首版测试前提双错（src1 用无 anthropic 的默认 fixture）——修正测试后以 git stash 复验「无修复必红、有修复必绿」（RED=ImportConflict 未抛出）。
Security-triage #3: complete (tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q' → 516 passed, 2 subtests passed in 181.78s (0:03:01))

## 2026-12-08 安全评审 triage #4（triage #3 提交的自动评审，4 项）
- 修 #2：anthropic 落点比对改 stored 原样 vs 源单次剥离——二次剥 /v1 会把「带 /v1 的 binding」与「AF 形源声明」判等（逐字直通落点不同，判等吞掉归一机会；userinfo 残留同理）。判不等 → 冲突 → overwrite 归一为 AF 形（即评审建议的显式授权重写路径）。
- 修 #3：_af_base_url 统一重建——userinfo/query/fragment 一律不落 bindings.json、不进预览（原先仅 userinfo 分支重建，无 userinfo 时 query/fragment 原样穿透）。
- 修 #4：_http_url_problem 校验 scheme/主机名/端口（端口越界在 .port 取值才抛 ValueError，urlsplit 试解析拦不住，原实现 500 炸预览/apply）——问题进 invalid 清单 fail-closed；_af_base_url 端口取值护栏（不炸，原样返回交校验层拒收）。
- Ruling（#1 不改，重申 triage #3 #2 裁决）：连接时本地目的地策略不引入——目标机回环上游是引擎特性正身（管理员显式启用即 opt-in）；DNS 解析可在转发前变化使任何导入时判定失真，故分类仅定默认态+标注（安全方向：可证回环才禁用），死端点可见性由 Task 5 健康徽标承担；域名类端点在导入时解析会引入网络依赖且 DNS rebinding 下无静态答案。
- 验证注：test_stored_v1_form 首版又犯「前提双触发」（seed api_key 与源不同，冲突来自密钥差异）——对齐密钥后以 assertRaises 处 RED 复验（ImportConflict not raised）。
Security-triage #4: complete (tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q --ignore=tests/test_health.py' → 519 passed, 2 subtests passed in 181.41s (0:03:01)；test_health.py 为 Task 5 RED 在制，缺 health.py 收集错误属预期)

## 2026-12-08 Task 5（C 后端能力与健康：capabilities/upstreams_health/周期探测与退避）
- /api/status 增 capabilities={engine_domain（引擎域有实例在册，无实例即无面板可渲染——按声明渲染不平台硬编码）, gpu（read_nvidia_smi source 唯一事实源，随机器如实 bool）} 与 upstreams_health=[{id, state, last_checked}]。
- Ruling（engine_domain 判据）：plan §C「按引擎域实现存在与是否有引擎实例判定」落地为 bool(engines.json 实例)——网关构建恒含引擎域实现，「实现存在」因子恒真，判据收敛到实例在册；错则空引擎机器渲染引擎面板（即用户投诉的空壳），窄判据无反向伤害。
- Ruling（探测方式 = TCP 探活，云/本地同规则）：徽标回答「本机可达性」（串机死端点问题面），不带鉴权不做协议假设——/v1/models 会把坏 key 的 401 抖成 down 误导；plan §C 明示二选一。错则端点活但语义坏显示 ok——可见性由请求观测面承担。
- 周期探测：独立守护线程 1s 拍，只探「到期」的启用+绑定上游；间隔 config/health.json interval_s（缺省 60s，5–3600 越界/未知字段 fail-closed 拒读，load_root 入校验清单）；失败指数退避 2^n×interval 封顶 16×，成功归零；探测绝不阻塞转发路径与启动（make_server 组装、GatewayServer.server_close 停线程）。
- 状态语义：ok/down=探测；unbound/disabled=配置派生（不探测）；未探测的启用上游如实呈现 down（fail-closed），启动即发的首个探测拍数秒内纠正；配置损坏 probe_once 吞掉不炸线程（损坏态由装载/HTTP 面如实报错）。
- 验证注：HTTP 三态测试首版误触 model_conflict fail-closed（假引擎与 upstream 同模型名）——模型名错开即过，校验语义正确性的旁证。
Task 5: complete (commits 95cf362..9d0f8ed, tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q' → 533 passed, 2 subtests passed in 184.76s (0:03:04))

## 2026-12-08 安全评审 triage #5（URL 硬化提交的自动评审，2 项）
- 修 #1：空白/控制字符在解析前拒收（_http_url_problem 首查）——urlsplit 会静默剥 tab/换行（清洗后入库的 differential），原始串带垃圾该 invalid 让操作者改源；测试注：mini-parser 不处理 YAML 转义，fixture 用字面 TAB。
- Ruling（#2 不改）：路径内嵌凭据不特判——path 是上游端点事实的一部分（与 host 同级），预览展示与落盘内容一致（无 differential，操作者确认前看得到全部落点）；IF 约定凭据走 api_key/secrets（已映射 secrets/<ref>），path 认证形态不做检测/重组（启发式不可靠，模板重组是新特性非本版范围）；bindings.json 0600 在用户自有数据根。
Security-triage #5: complete (tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q' → 534 passed, 2 subtests passed in 184.96s (0:03:04))

## 2026-12-08 安全评审 triage #6（Task 5 提交的自动评审，4 项）
- 修 #2：单探墙钟上限——socket timeout 不约束 getaddrinfo 与多地址尝试（解析无超时参数），探测改工作线程 + join(timeout+2s) 封顶，超时判 down；迟到结果只留在弃线程内不发布（一个慢端点不拖住整个探测拍；弃线程 daemon 自灭）。
- 修 #3：健康结果归属被探端点——state 带 base；binding 换端点 → snapshot 立即呈现 down/last_checked=None（unverified，快照比对当前配置零窗口），且即刻到期重探（不等退避/间隔）。发布侧残余竞态（probe_once 读配置后配置被改）由下一拍自愈（base 失配 → unverified → 重探）。
- Ruling（#1 不改）：探测不设目的地策略——探测目标与转发目标严格同源（同一 bindings），探测不创造新可达面；引擎特性要求回环探测（127.x 引擎端口即特性本身）；「公网 binding 解析后拒私网」反而会把合法私网/本机上游误伤，且与 host_scope 语义重复。可达性判定与转发共享同一事实源，无 differential。
- Ruling（#4 不改）：per-profile 健康不迁出 /api/status——0.1.x 管理面回环无鉴权是既定裁定（server 注释在案；/admin/profiles 等全量管理 CRUD 同面同权），健康行信息量不超出既有 admin 面；网关绑定 127.0.0.1，远程暴露非 0.1.x 姿态（双机验收经 ssh）。若未来引入远程管理鉴权，本面随全量 admin 一起迁移。
Security-triage #6: complete (tests: bash -c 'cd packages/product/gateway && python -m pytest tests/ -q' → 536 passed, 2 subtests passed in 186.93s (0:03:06))

## Task 6: C 前端门控渲染

Task 6: Ruling: PUT /admin/profiles 增加 write-only `key` 通道 — 探索发现 /admin/upstreams 移除后，管理面没有任何上游凭据写路径（profiles 只收 credential_ref，无 secrets 端点）；A2 自身规则「输入契约不变（条目仍带明文 key）」对上游域的忠实完成 = profiles PUT 收 write-only key，与 /admin/keys 同则：CAS 先行、secrets 落盘在后（409 零副作用）、明文只进 secrets/upstreams/<pid>（0600）、全量替换清孤儿槽位、key 与他指 credential_ref 并存 fail-closed。否则控制台无法写入上游凭据，「控制台管理云上游」产品承诺断链 — 若误：凭据写路径与 CAS 语义不一致；已按 A2 时序实现，test_http_admin.py::ProfilesKeyChannelTest 6 例（4 RED（400 未知字段=能力缺失）→ GREEN，admin 契约 11 passed）。

### 安全评审 #7（commit 37212a5，write-only key 通道）— 5 findings

- Task 6: Ruling: #1 [HIGH] CAS 竞态（profiles.json 提交后 secrets 落盘中断）— no-change，与 /admin/keys A2 时序（安全评审 #1 已裁决）同一窗口同一后果：新值缺失 → read_secret None → effective api_key="" → 上游 401 显性失败（fail-closed，无错凭据、无明文泄露）；轮换中断 → 旧值延续。建议的 versioned-slot 事务锁在 loopback 单管理员单写者回环下收益不成比例 — 若误：新凭据重试前不可用（显性错误非静默）。
- Task 6: fixed #2 [MEDIUM] 孤儿判定按 profile id 误删他指共享槽位（真实凭据丢失缺陷：credential_ref 可指非 id 名槽位，无关 PUT 全量替换即删）→ keep 改按「已提交 credential_ref 引用集」basename — test_shared_foreign_ref_slot_survives_replace RED（槽位被误删）→ GREEN。
- Task 6: fixed #5 [MEDIUM] 明文进 Authorization 头，控制字符（CRLF 头注入形）未拒 → 写通道拒收 ord<32/127，空格为合法 header 内容不拒；issue 只述形状不回显值 — test_key_with_control_chars_rejected RED（注入形 200）→ GREEN。
- Task 6: covered-by-design #3 [MEDIUM] 上游凭据脱敏 — _known_secrets()._profiles() 早已按 credential_ref 解析全集入脱敏集（含 disabled/unbound，此前评审裁决）；按评审要求补回归钉 test_profile_key_value_also_redacted（write-only 通道写入 → model 误填 → [redacted]），钉测试先行通过属预期（钉住既有覆盖，非新行为）。
- Task 6: Ruling: #4 [MEDIUM] secrets/upstreams 符号链接删除面 — no-change：实例配置只在操作员私有的用户数据目录（0600/0700），能在该目录植 symlink 即已具备数据目录写权限 = 整体已失守（可直接改 profiles.json）；O_NOFOLLOW 模式（importer.py）针对的是不受信导入归档输入类，不适用于自有数据目录 — 若误：需本地数据目录写权限方可触发。
- 门禁：python -m pytest tests/ -q → 545 passed, 2 subtests（192s）。

### Task 6 第 1 块：分层客户端 + 路由页（健康徽标/接入声明/编辑停用）

- Task 6: Ruling: 控制台上游页换分层事实源 — /admin/upstreams 移除（A1）后 RoutingPage/ModelsPage 整面对死端点；客户端重写为 fetchUpstreamsLayered（GET profiles+bindings 合并行）+ putProfiles/putBindings 分域 CAS（verdict 语义平移不变）；凭据经 write-only key 通道进 PUT 请求体，GET 永不回显（表单编辑留空=保持原值）。
- 健康徽标：route-health-<id> 四态（正常/不可达/未绑定/已停用），down/unbound 操作置灰（编辑+停用切换均 disabled）；行状态单源 = /api/status upstreams_health，status 缺失时客户端降级派生（enabled→down fail-closed，disabled→不置灰可再启用）。
- 接入声明（计划 §C）：支持 Anthropic 客户端（Claude Code）开关（默认开）+ 可选 anthropic 端点字段（勾选时显示，双端点直通落 bindings.anthropic_base_url）+ 派生模式显示 关闭/桥接/直通（route-anthropic-mode，随输入即时派生）。
- 新增行操作：编辑（载入现存行、key 留空保持、保存改原 id 不新建）、停用/启用切换（profiles PUT 翻转 enabled）。
- 附带修复（Task 6 门禁拥有权）：SettingsPanel.import.test.tsx 预存 typecheck 错误（TS2349，闭包内赋值 + null 初始化的 CFA 收窄）改 undefined 初始化；ModelsPage/App.test fixtures 迁移到分层端点。
- 门禁：npx vitest run → 58 files / 555 passed；tsc --noEmit → 0 errors；eslint → clean。

### Task 6 第 2 块：能力门控渲染 + 安全评审 #8

- 能力门控（计划 §C）：StatusPage 引擎/GPU 面板按 /api/status capabilities 渲染——engine_domain=false → engine-block-offline「本机未启用」折叠（替代空壳空态）；gpu=false → gpu-block-offline（/api/gpu source 为唯一事实源一致）；capabilities 缺失（旧网关形）维持现状不折叠（防误折叠回归，Review Focus）。Shell 能力包/装机向导同则折叠（与状态页共享 ["af-status"] 缓存）；云端/安全/异常不门控（§C 未列）。
- 安全评审 #8（commit 1dd2370，路由页写流）— 3 findings：
- Task 6: Ruling: #1 [MEDIUM] 双域写非原子（profiles 成功 + bindings 失败的混合窗）— no-change：网关侧跨域事务超出 0.1.x loopback 单管理员管理面比例；混合窗内两个端点均为操作员曾配置的目的地（非攻击者可选主机），暴露 = 凭据短暂到达另一操作员配置端点，且 verdict 如实呈现 failed、重试即收敛；导入写路径（_write_af_upstreams）为同一双域时序 — 若误：需同时改指向 + 轮换 + bindings 恰好 409 才触发，瞬态。
- Task 6: fixed #2 [MEDIUM] stale 编辑静默回滚他人 ingress 收紧 → 编辑打开时快照 profile 原文，保存时与最新值比对，条目已被他人改动（含删除）即 conflict 拒写 — RoutingPage 并发写防御 RED（stale save must not PUT）→ GREEN。
- Task 6: fixed #3 [MEDIUM] 停用操作可能反向启用（从最新值反转）→ 目标态取自点击时所见（!row.enabled），目标态已被他人达成即 no-op 成功幂等，期间其他并发改动 CAS 409 拒绝 — RED（no-op toggle must not PUT）→ GREEN。
- 门禁：npx vitest run → 58 files / 562 passed；tsc --noEmit → 0；eslint → 0。

Task 6: complete (commits 7164508..0aa06a2，含评审 #7/#8 两轮 triage；tests: python -m pytest tests/ -q → 545 passed, 2 subtests（191s）；npx vitest run → 58 files / 562 passed；tsc --noEmit → 0；eslint → 0)

## Task 7: C1 命名清理

- Task 7: Ruling: IF 残留 vs 事实性引用的界线 — 产品自命名残留清理（index.html <title>、关于卡「InferFabric 网关」→ AtlasFabric）；导入面文案中的「InferFabric 配置根/根目录路径」为迁移源事实指称（用户导入的源就是 InferFabric 装机），非残留，保留不改；islands/api 注释中的契约源出处（代码注释不进 bundle、且为事实出处）保留 — 若误：改掉迁移源指称会让导入指引失真。
- RED→GREEN：index.html title 断言 + SettingsPanel 关于卡标签断言（2 例 RED → GREEN）；SettingsPanel 为 legacy 岛面不经 Shell 挂载，测试放其自身 harness（首版误挂 Shell 导航已纠正）。
- 门禁：npx vitest run → 58 files / 564 passed；tsc --noEmit → 0；eslint → 0。

Task 7: complete (commits 248621d..8c85521；tests: npx vitest run → 564 passed; tsc 0; eslint 0)

## Task 8: A3 配置脚手架与文档（init + 模板 + 零实例防回归）

- Task 8: Ruling: 「注释化示例条目」的载体 — JSON 无注释语法，注释化落为条目自描述字段（profile.note / key.name）+ docs/architecture/config-reference.md 字段参考表；模板保持合法 JSON（init 逐文件解析自检 + _validate_* 同一校验断言不漂移）——若误：模板带注释即解析失败，零起点路径断裂。
- Task 8: Ruling: 模板 = PUT payload 形态（keys.json 示例条目含明文 key 字段）而非存储形态 — 模板是操作员的字段参考（该向 /admin/keys POST 什么），_validate_keys 校验的就是 payload 形；disabled 示例 key（enabled=false）不构成可用凭据（鉴权侧 enabled=false 恒拒）；首启 migrate_legacy_keys 自动收敛为 ref 形（幂等、.bak 回滚材料，test_init_scaffolds_fresh_root 钉住整个生命周期）——若误：payload/存储两形任一不被钉住，模板与 API 漂移。
- Task 8: Ruling: init 不生成活性随机 key、不调 load_root — 计划 §A3 说「合成示例 key」（模板字段参考语义），生成活性 key 是计划外功能面（stdout 泄露面 + 会话外持久化凭据）；init 是纯文件脚手架，迁移归网关首启持锁执行（load_root 会跑 migrate_*，init 调用即副作用越权）——若误：init 期间写 secrets/ 与回滚材料时序混乱。
- config._ensure_layout 从 load_root 提出（目录骨架与迁移解耦，init/网关共用同一布局逻辑；load_root 行为不变，既有 suite 验证）。
- 退出码 5 = 已有配置（fail-closed 不覆盖，O_EXCL 防竞态；2/3/4 已被 参数/端口/锁 占用）。
- 防回归断言（计划 Review Focus）：模板/示例无 sk- 形密钥、端点仅 .example/127.0.0.1、仓与制品零实例配置（rglob 扫描；模板目录、点目录、node_modules 豁免）。
- 配置 diff（计划 §A3 两级对比）不在 Task 8 一行交付内 — deferred，后续裁决。
- 门禁：python -m pytest tests/ -q → 552 passed, 2 subtests（193s；test_scaffold.py 7 例 RED→GREEN）。

Task 8: complete (commits 3a82f38..4a1787a；tests: python -m pytest tests/ -q → 552 passed, 2 subtests（193s）)

### 安全评审 #9（commit 4a1787a，Task 8 脚手架）— 3 findings

- Task 8: fixed #1 [MEDIUM] init 在 0.1.7 旧库旁生成脚手架 → 迁移见 profiles+bindings 已齐即 no-op（回滚材料语义），旧上游被静默跳过 → init 拒绝 legacy_store_present（exit 5，引导先启动网关完成持锁迁移），并与网关同锁（gateway.lock，锁持 exit 4）复检 + 生成关 TOCTOU — test_init_refuses_legacy_store / test_init_refuses_when_gateway_lock_held RED→GREEN。
- Task 8: Ruling: #2 [MEDIUM] _ensure_layout 路径解析（属主/符号链接/TOCTOU 加固建议）— no-change：实例配置只在操作员自有数据根（--root 为操作员输入），能向该根植 symlink/换目录即已具备数据目录写权限 = 整体已失守（可直接改 profiles.json 或换掉整个 root）；与 Task 6 triage #4（secrets symlink 删除面）同一威胁模型，O_NOFOLLOW 类加固针对不受信导入输入类，不适用于自有数据根 — 若误：需本机对操作员数据根的写权限方可触发。
- Task 8: fixed #3 [MEDIUM] 首启零可用 key 引导缺失 — 设计保持 fail-closed（零可用 key = 数据面 401 是 0.1.7 既定姿态；回环 admin 无鉴权即引导路径；不自动签发活性 key——见本任务 Ruling）→ 补 config-reference.md「引导」节：首启先 PUT /admin/keys 建第一个 key 再接入客户端（文档属 A3 交付形态，非行为变更）。
- 门禁：python -m pytest tests/ -q → 554 passed, 2 subtests（192s）。

## 终审（whole-branch fresh review，merge-base 3180a71..HEAD）— 2 Critical + 17 Important + 1 Minor

- Final: fixed C1 config.py 重复 key id 静默共存（secrets 槽位互撞）— 迁移与 PUT 双路径 exact-dup + 大小写歧义 fail-closed（ConfigError「id 重复或大小写歧义（secrets 槽位互撞风险）」，derive id 前预检 case_collisions，不落任何写副作用）— test_duplicate_key_id_rejected / test_case_ambiguous_key_id_rejected（test_config_layering.py）RED→GREEN。
- Final: fixed C2 server.py admin secrets 槽位写绕过 CAS — 全部槽位写收敛 _ADMIN_WRITE_LOCK 串行化（与 CAS 修订校验同锁）— test_admin_slot_write_serialized（test_http_admin.py）RED→GREEN。
- Final: fixed I1 keys.json.bak 截断风险（直接覆盖写中途崩溃丢回滚材料）— tmp + os.replace 原子落盘（O_EXCL 0600 + fsync）— test_keys_bak_atomic_replace（test_config_layering.py）RED→GREEN。
- Final: fixed I2 不安全 legacy key id 令升级后网关起不来 — 迁移派生存储 id（derive_profile_id：非法字符净化 + 冲突后缀），原 id 保 name 字段 — test_legacy_key_unsafe_id_derived（test_config_layering.py）RED→GREEN。
- Final: fixed I5 cloud 原生直通非字节级透传（全量重序列化破坏原样字段）— 仅别名化字段重序列化，其余字节透传 — test_cloud_native_passthrough_byte_verbatim（test_cloud_http.py）RED→GREEN。
- Final: fixed I7 importer.py 先写 secrets 槽位后做 CAS 写 — CAS 失败时现场已带新凭据 — slot_writes 收集、两项 CAS 写全部成功后统一落槽 — test_cas_conflict_leaves_existing_secret_slot_untouched（test_importer.py）RED→GREEN（ImportSourceError 争用 + 槽位原值不变）。
- Final: fixed I8 覆盖导入重置既有条目管理面状态（enabled/ingress/note/source）— _candidate_for 携带 _keep（existing._prof 的管理面字段），内容变化时管理面状态保持 — test_overwrite_keeps_admin_state_when_content_changes（test_importer.py）RED→GREEN（key 轮换后 enabled=False/ingress/source=user/note 保持）。
- Final: fixed I9 既有无绑定 profile 阻塞无关导入（"binding openai_base_url 为空" raise）— 无绑定既有条目原样保留（不造绑定、不触发 base_url 校验），不参与合并 — test_unbound_profile_does_not_block_unrelated_import（test_importer.py）RED→GREEN。
- Final: fixed I11 桥接错误信令可回显上游凭据（上游把 key echo 进错误 message）— _scrub_secret_text 以在册 secrets 值打码，接入 JSON 错误信封与 SSE 错误帧（flat + nested 两形）— test_json_error_envelope_scrubs_upstream_echoed_credential / test_sse_error_frame_scrubs_upstream_echoed_credential（test_cloud_http.py）RED→GREEN。
- Final: fixed I12 engine_domain=bool(engines) 语义错位（新 GPU 宿主零实例看不见装机向导）— 宿主能力语义 engine_domain = bool(engines) or sys.platform.startswith("linux")（darwin 非宿主折叠）；StatusPage 离线文案同步 — test_status_capabilities_and_upstreams_health 钉住改判（assertIs 布尔平台表达式）RED→GREEN。
- Final: fixed I13 /api/status 同步调 nvidia-smi（引擎加载卡顿 vs launcher 1s fetchOk 预算）— read_nvidia_smi(timeout) 参数化 + _gpu_capability() TTL 5s 缓存（探测预算 0.5s），/api/gpu 保持全预算 — test_status_gpu_probe_throttled_within_ttl（test_http_admin.py）RED→GREEN（2 请求 1 探测，timeout ≤1.0）。
- Final: fixed I14 健康周期探测串行（多条目超时叠加超 pass-deadline）— probe_once 到期条目逐条 daemon 线程并行探测，join 预算 timeout_s+3.0，掉队者判 down（fail-closed 不变）— test_probe_once_probes_due_entries_concurrently（test_health.py）RED→GREEN（max_active ≥2 且双 ok）。
- Final: fixed I15 导入确认表缺决策字段 + 分类仅凭 OpenAI URL（回环 anthropic 端点误判云）— 网关分类 engine = loopback(OpenAI base) or loopback(anthropic base)；ImportCard 确认表补 分类/启用/anthropic 接入/模式 列（imp-cat-*/imp-anth-* testid）+ 来源机器标注输入双按钮生效（source_host）— test_loopback_anthropic_endpoint_classified_engine（test_importer.py）+ console ImportCard 决策字段断言 RED→GREEN。
- Final: fixed I16 发型 bin 拒绝 init/config 子命令 + 配置 diff 两级对比未实现（revoked 此前 deferred 裁决：plan §A3 用户第三批裁决补充明确要求）— __main__ _cmd_config（export 脱敏导出 / diff schema 漂移 / diff --against 跨端对比，exit 0/1/2，--help epilog 自足四域字段参考）；bin cmdPythonPassthrough 透传 init|config；lib.cjs gatewaySourceDir 增 ATLASFABRIC_GATEWAY_DIR 开发覆盖（vendor 快照先行语义不变）— test_config_cli.py（export 脱敏/--out、diff 漂移 exit 1、--against 对比）+ spawn.test.cjs test_init_and_config_subcommands_passthrough RED→GREEN。
- Final: fixed I17 package.json 仍 0.1.8 — bump 0.1.9 + CHANGELOG [0.1.17] 加行（硬规则：PR 内 bump + CHANGELOG；CHANGELOG 台账号 = A 系版本，gateway __version__ 0.1.9 同步）— spawn.test.cjs 版本位断言 RED→GREEN。
- Final: fixed I3（补录，压缩窗口曾遗失）upgrade.py restore 把「manifest 未枚举 secrets 域」当「备份时为空」— 回退 0.1.8 代备份删除现场 cloud_secrets.env（凭据不可再生）— 残留对账仅在 manifest 枚举过 secrets 域时执行，未枚举代现场 secrets 全保留（孤儿文件无害可清；旧代明文 keys.json/upstreams.json 回填后逐条迁移自建缺失槽位，语义收敛）— test_restore_preserves_secrets_when_manifest_predates_enumeration（test_upgrade.py）RED→GREEN（restore 后现场凭据原值在册）。
- Final: Ruling: I4 /v1/messages 判定顺序不统一 — no-change：engines.json/cloud.json 不携带 ingress 字段，门控不可表达；cloud 分协议 base 即 plan A1b 自身的声明机制；discovery anthropic=True 语义即「桥可用」；且无代码路径写出 kind=engine profile — 若误：需先给两域补 ingress 字段并迁移，属计划外功能面。
- Final: Ruling: I6 混窗期新凭据写旧端点 — no-change（延伸 triage #8 #1）：bindings 并发由 CAS 覆盖；目的地为操作员显式配置；瞬态不一致重试收敛 — 若误：操作员在两窗间手工配错端点，属配置操作面非代码缺陷。
- Final: Ruling: I10 URL userinfo 回显 / GET /admin/engines 内联 key — mostly no-change：userinfo 为操作员回环往返完整性（脱敏反而破坏自检）；engines 域 secrets 迁移超出本计划范围 — 若误：单机操作员自身可见自身凭据，无越权面。
- Final: Ruling: I16 文档半（config-reference.md 不入 package 文件清单）— CLI 文档可达性由 `atlasfabric config --help` epilog 自足承担（四域字段 + 写语义 + 退出码），包内复制 md 反与 docs/architecture/config-reference.md 漂移 — 若误：help 释义滞后，修订面在 epilog 单点。
- Final: minor (deferred): M1 test_scaffold.py:69 rglob 扫描覆盖模板与仓面、未覆盖打包 tarball — 打包期检查归发布链（CI build 后置），实施面不改。
- 门禁（终审修复批次全量）：gateway python -m pytest tests/ -q → 574 passed, 2 subtests；console npx vitest run → 58 files / 566 passed + tsc --noEmit 0 + eslint 0；bin node --test bin/lib.test.cjs bin/spawn.test.cjs → 11/11（ATLASFABRIC_GATEWAY_DIR 指向源码树，vendor 快照为 0.1.8 旧构建属发布链重建范围）。

### 自动安全评审 #10（55a7780 终审修复批次的提交后自动评审）— 12 findings：4 fixed / 8 ruled

- Sec#10: fixed #3 [HIGH] 数据面 JSON 解析差分绕过模型路由 — 路由按 json.loads（重复成员后者胜）取 model、直通转发原始字节，上游解析器可取前者，per-profile 模型约束可被差分化绕过 — 路由解析挂 object_pairs_hook 拒绝重复成员名（RFC 8259 SHOULD unique），重复即 400 duplicate_json（独立记账/审计原因），不路由不转发；直通保真只在无歧义模型选择子上进行 — test_duplicate_model_member_rejected_before_routing（test_cloud_http.py）RED（200 转发≠400）→ GREEN，stub.received 空。
- Sec#10: fixed #8 [MEDIUM] config export --out 跟随符号链接写穿目标 + O_CREAT 对已存在文件不收敛权限 — O_NOFOLLOW 拒链接（fail-closed 干净报错 out_unwritable exit 2）+ fchmod 恒定 0600 — test_export_out_rejects_symlink_and_pins_0600（test_config_cli.py）RED（exit 0 写穿）→ GREEN（目标未动 + 0644→0600）。
- Sec#10: fixed #9 [MEDIUM] 导入确认表开关失真 — overwrite 保留管理员态（I8）后预览行 enabled 仍按分类给新条目默认，既有停用云条目被显示为「云 · 启用」— 网关预览 enabled 报告落盘后状态（既有档案 _prof.enabled 为 bool 时以其为准，新条目才按分类默认）；ImportCard 开关列按预览行 enabled 渲染「导入后启用/停用」（缺省回退分类默认，旧载荷兼容）— test_preview_reports_post_apply_enabled_for_overwrite（test_importer.py）+ SettingsPage.import.test.tsx 停用云条目断言，双端 RED→GREEN。
- Sec#10: ruled #10 [MEDIUM] 确认表凭据型 URL 回显 — no-change（已缓解）：预览两 URL（base_url/anthropic_base_url）出站前均经 _redact_base（importer.py:398——剥 userinfo + 去 query/fragment，评审 #3 既有面），确认表只渲染投影值；改动点在服务端投影不在控制台。
- Sec#10: Ruling: #1 [HIGH] 导入「profiles+bindings 双 CAS 后落凭据槽」非单事务 — no-change（延伸 I7/I6 裁决）：崩溃窗口残留 = 新绑定指向旧槽值或缺槽——缺槽 fail-closed（401/502），旧值路径收敛于重试；代际事务（不可变版本化引用）属架构级改造出计划范围 — 若误：导入中途崩溃后操作员重跑导入即收敛。
- Sec#10: Ruling: #4 [MEDIUM] key 轮换策略与凭据分两写 — no-change（与 #1 同类）：崩溃窗口 = 旧 key 短暂仍有效（≤秒级，操作员动作触发非攻击者可控时序），重试收敛；inference 校验 key_digest 属新机件出范围 — 若误：轮换中断后操作员重 PUT 即收敛。
- Sec#10: Ruling: #5 [HIGH] bin 启动器不可信代码加载 — no-change（前提不成立）：数据根不参与代码解析（gatewaySourceDir 基于 __dirname 安装位 + vendor 快照 + ATLASFABRIC_GATEWAY_DIR 显式开发覆盖）；能写操作员环境变量者本可直接注 PYTHONPATH——env 覆盖面不高于既有面；生产构建 vendor 先行。
- Sec#10: Ruling: #2 [MEDIUM] 回环分类按 URL 文本而非实际连接目标 — no-change：分类是导入默认开关（引擎→停用）的启发式非安全边界；边界 = 回环 admin + 确认表显式端点呈现（I15 决策字段）+ 操作员编辑面；回环目的地本身是引擎接入的合法形态。
- Sec#10: Ruling: #6 [MEDIUM] 脱敏导出 profiles 明文整拷 — no-change：A1 schema fail-closed 拒收未知字段（credential_ref 间接即设计点，凭据值不在 profiles 域）；note 为操作员自由文本、可携性是 §A3 明文可携的意图；write 侧校验使投影去字段冗余。
- Sec#10: Ruling: #7 [MEDIUM] 导出暴露 key sha256[:16] 离线比对面 — no-change：截断指纹即计划 §A3 用户裁决的对比机制（「keys/secrets 只出 sha256[:16] 指纹」）；高熵 key 的 64 位离线爆破不可行；导出文件是操作员手动产出并选择流向的工件。
- Sec#10: Ruling: #11 [MEDIUM] 「枚举过 secrets 域但为空」的备份回退不清理现场新增凭据 — no-change（I3 裁决的既定保守方向）：假保留成本 = 孤儿文件（无害可清），假清理成本 = 凭据不可再生——不对称成立；manifest 加版本/捕获标志属格式变更，收益不抵兼容负担。
- Sec#10: Ruling: #12 [MEDIUM] 健康探测线程扇出无上界 — no-change（已核）：probe 循环串行（health.py:157-159 while wait(1.0) 同步调 probe_once，拍与拍不重叠），线程数上界 = 操作员配置的启用+绑定上游数；固定 worker 池属重构，当前上界（单操作员桌面网关量级）不构成风险。
- 门禁：gateway python -m pytest tests/ -q → 577 passed, 2 subtests（574+3 新测试）；console vitest 58 files / 566 passed + tsc 0 + eslint 0；bin 12/12。

### Mac 端双机验收（af9bddb，darwin-arm）— 不通过：F1 阻塞 + F2 假绿 + F3 darwin flake → 三项全修

- Mac 验收（head af9bddb）：console 566/0/0 一致 ✓；抽验 ①engine_domain=false（I12 darwin 语义）②init+config diff ③导入决策字段+source_host 落盘 note 全过 ✓；gateway 573+1 failed、bin 10/12。验收评论由 Mac 以消息回执、vince-pc 转贴 PR。
- MacF1: fixed [HIGH/阻塞] 裸 serve 全新 root 崩溃 — 评审重排把 serve 路径 locking.acquire 提到 load_root 之前，0.1.6 隐式建根语义丢失（锁文件父目录不存在 FileNotFoundError @ locking.py:54；init 路径因 _ensure_layout 先于 acquire 而幸免）— serve 路径 acquire 前补 config._ensure_layout(root)（锁外只建空骨架，迁移仍归持锁 load_root，TOCTOU 理由不变）— RED 经 F2 去假绿后的 bin spawn 测试（test_start_status_stop_roundtrip 等 2 例跑源码即 FileNotFoundError）→ GREEN 12/12 + 手工复现 `python -m atlasfabric_gateway --root <fresh>` healthz OK、目录骨架齐全。
- MacF2: fixed [门禁完整性] vince-pc bin 12/12 假绿 — gatewaySourceDir vendor 先行、start 类测试未 pin ATLASFABRIC_GATEWAY_DIR → start 路径实际跑树内旧 vendor 快照，本 PR start 段从未被覆盖 — spawn 测试全量 pin（devEnv 助手，5 处对准源码；与 init/config 测试同规）— pin 后立即 RED（暴露 F1）→ F1 修复后 GREEN；vendor 快照重建仍归发布链（本分支不混入）。
- MacF3: fixed [低/darwin] test_listening_socket_ok 时序敏感 — listen(1) 从不 accept + 立即二次连接，macOS accept 队列行为差异致全量套件偶发失败（单文件跑绿）— 测试侧修：backlog 8 + 后台 daemon accept 线程消化连接（探活语义=端口在听，产品 probe_tcp 无恙）— Linux 16/16；darwin 复跑由 Mac 端验收确认。
- 门禁（F1/F2/F3 修复后）：gateway 577 passed, 2 subtests；console 566 + tsc 0 + eslint 0（console 未触碰，沿用本窗证据）；bin 12/12（真覆盖源码）。

### 自动安全评审 #12（f2ad78a MacF1 修复批次的提交后自动评审）— 2 findings：1 fixed / 1 ruled（半修半裁）

- Sec#12: fixed #1 [MEDIUM] 首启骨架目录权限随 umask 松动 — MacF1 修复把 _ensure_layout 提到 acquire 前（建根时机前置，函数本身语义未变），评审指出 config/data/logs 建 0775（umask 0002 下）——请求日志属隐私面 — 全骨架 mode=0o700 显式化（mkdir mode 与 ~umask 相交，0002/0022 下恒 0700）；存量目录不回溯收紧（exist_ok 不 chmod，与 0.1.8 语义一致）— test_ensure_layout_owner_only_under_lax_umask（test_scaffold.py，umask 0002 夹具）RED（0o775≠0o700）→ GREEN。
- Sec#12: Ruling: #1 半（属主/可写性检查 + 「锁先于其余骨架」）— no-change：操作员自有数据根威胁模型（安全评审 #9 #2 / Task 6 triage #4 既裁）——能向父目录植 symlink/换属主者已具等价写权限；「锁先于骨架」会重引 F1（锁文件父目录必须先在），锁外只建空骨架不触碰 config 域文件即 F1 修复的原有边界 — 若误：多用户共享组可写父目录场景，与 #9 #2 接受面一致。
- Sec#12: Ruling: #2 [MEDIUM] 首启建目录 symlink 穿越 — no-change：即 #9 #2 裁决的同一威胁模型原样重述（O_NOFOLLOW 类加固针对不受信导入输入类；数据根为操作员显式输入，父目录写权限 = 整体已失守）— 若误：同上。
- 残留（评审范围外，后续处理）：data/requests.db 文件本体由 sqlite 以 umask 建权（0644&~umask），与目录同隐私类；本批次不扩面，记后续裁决。
- 门禁：test_scaffold/config_layering/config_cli/upgrade 69 passed；全量套件 python -m pytest tests/ -q → 578 passed, 2 subtests（577+1 新测试）。

### Mac 端第二回执（af9bddb，darwin-arm）— 条件通过（P1 阻塞项），三 findings 与首轮同源、均已修；小观察 lockfile 已就地收编

- Mac 第二轮验收（head af9bddb——早于 F1/F2/F3 修复提交 f2ad78a）：结论「条件通过，1 阻塞项」；抽验面全过（engine_domain=false、init exit 0/二次 exit 5、config diff drift=[]、loopback-anthropic→engine I15 实证、source_host note 落盘、secrets 0600）。
- F-1（= 首轮 F1，同根因同修法）fresh-root serve 崩溃：`__main__.py` acquire 先于 load_root、locking.py:54 os.open 父目录缺失；Mac 亦建议「serve 路径 acquire 前补 root.mkdir」——与已提交 f2ad78a 修复一致，Linux 侧 RED→GREEN 已记账（MacF1 条目）。
- F-2（= 首轮 F2）spawn 测试 vendor 假绿：与已提交 f2ad78a devEnv 全量 pin 一致。
- F-3（= 首轮 F3）darwin listener flake：Mac 深挖根因 ECONNRESET 54——listen(1) 下首条未 accept 连接被客户端关闭后的第二个 SYN 触发内核 RST，50/50 churn 复现；与已提交 f2ad78a 测试侧修（backlog 8 + daemon accept 线程）机制对齐；darwin 全绿复跑 574 passed（passive-connect 插件轮）。
- 小观察（非阻塞）：package-lock.json packages/product 版本位 0.1.3 vs package.json 0.1.9（I17 bump 未同步 lockfile）；Mac 建议「发布链宜随 bump 重生成」— **就地收编**：`npm install --package-lock-only --ignore-scripts` 重生成，diff 仅该 workspace 版本行（无依赖变动），提交 c472450；遗留备份 /tmp/af-lockfile-pre-regen-20261208.bak — 若误：lockfile 重生成面扩大，diff 已逐行核验为单行。
- Mac 报告原文按其授权（「本条消息可直接交 vince-pc 转贴」）由 vince-pc 转贴 PR #62 并附处置对照。
- 门禁：lockfile 收编不触碰代码与测试面（vitest/tsc/eslint/pytest 不受 lockfile 版本位影响），沿用本窗既有证据（gateway 578、console 566+tsc 0+eslint 0、bin 12/12）；darwin 终验申请已发（head c472450）。

### Mac 端终验回执（e385394，darwin-arm）— 终验通过，双机验收关闭，无 finding

- Mac 终验（head e385394，worktree /tmp/af-019-accept reset 到位，验收后树干净）：gateway pytest ×3 全量轮均 578 passed + 2 subtests（较二轮 574 净增 4 = 新增评审测试）；test_listening_socket_ok 全量 churn 下 3/3 轮零 flake（二轮 ~75%/轮 flake）；console vitest 58 files/566 + tsc 0 + eslint 0；bin 12/12（二轮 10/12）。
- F-1 活体复验：裸 serve 全新 root → 正常起服（version 0.1.9）+ healthz 200 + SIGTERM 干净退出；init exit 0 / 二次 exit 5 fail-closed 不回归。
- 骨架权限（umask 022 darwin 默认）：serve 建根与 init 建根两处 root/config/data/logs/secrets 全部 0700，config 文件 0600（Sec#12 修复 darwin 实证）。
- F-2 实质核验 + lockfile 核验：devEnv 双 pin 消除 vendor 直通；packages/product lockfile 版本位 0.1.9 与 package.json 一致（c472450 单行实测）。
- 通报口径更正（Mac 指出）：终验申请称「自 af9bddb 新增 5 提交」实为 **8 提交**（漏列 f8a45ed 安全评审 #10 修复批 + 549baf5/b2d9656 两 docs）——vince-pc 通报口径错误，Mac 已目审 f8a45ed 且门禁全覆盖，无需返工；后续跨机通报列全提交清单。
- 遗留（均非阻塞，转后续裁决）：① gateway 仓无 python 环境声明（无 pyproject/requirements），Mac runner 借用 InferFabric/.venv——发布链宜固定 runner 声明保双端可复现；② 环境残留（stub_engine ×15、僵尸 LISTENER ×8+）非本验收产物，未处理。
- 结论：二轮三 findings 修复全部 darwin 实证收口；**#62 具备合入条件，合入 + 0.1.9 发布链待用户批准**（红线：merge 需用户裁决）。

### 发布链闭环（main 7d2c08f）——终件双端验收 + publish 放行 + 裁决记录

- 用户批准合入 #62 后启动发布链。发布前补产品包 CHANGELOG [0.1.9] 候选条目缺口（tgz 内携链，镜像 0.1.8 惯例，11663b2 随 #62 入 main）；CI 复跑绿后合入（main ad960a2）。
- **发布链实测暴露构建机件真回归 → PR #68**：build-product.mjs 确定性重 pack 的 ustar 拆分窗口缺陷——vendor 内嵌网关源新增 config_templates/ 使最长路径 106 字符，lastIndexOf("/", len-100) 窗口漏掉 index 92 唯一合法切点 → 误报「路径过长无法 ustar 编码」。TDD 修复：拆分提取纯函数 ustarSplit（自串尾回退）+ 回归测试 6 例；RED（模块缺失 exit 1）→ GREEN 6/6 → 端到端此前 AUDIT FAIL 现审计通过。CI 绿后合入（main 7d2c08f）。
- 终件重打（构建自 7d2c08f）：58,106,719 bytes，SHA256 `d14e91f7abb29fa4871da78f77b4d2c2daf7584aff2e5599c5373af03efb214b`；与修复 worktree 产物逐字节一致（确定性重 pack 实证）。
- vince-pc 原件冒烟（隔离 HOME/prefix/root）：install exit 0 → init exit 0（四件套）→ start exit 0 → healthz 200 → console 伺服 200（1,517,728B）→ stop exit 0；受管目录 0700。首次尝试曾以 npm pack --ignore-scripts 产 229KB 伪候选（缺 vendor/console/审计），已废弃并改走 build-product.mjs 全链（教训：发布件只认 build-product 产物）。
- Mac 终件验收（release v0.1.9 原件下载）：sha256sum -c OK（双端同值）；隔离安装 exit 0；init exit 0/二次 exit 5；打包态 start（不设 ATLASFABRIC_PYTHON/GATEWAY_DIR）= vendor darwin-arm64 python 实证（`<root>/runtime/.../python3.11 -m atlasfabric_gateway`）；healthz/GET /（1,517,728B）/api/status(version 0.1.9) 全 200；stop 干净、pid 消失端口释放。
- **Ruling: Mac FAIL 项「root=0755≠0700」——裁定非阻塞（选项②，受管口径 = 四子目录）**：打包态 node 启动器 ensureRuntime 先建根（mkdirSync 无显式 mode，0755@umask022，bin/lib.cjs:52），python _ensure_layout 按「存量不回溯」既定裁决不 chmod（config.py:58 exist_ok 语义，Sec#12 记账）；0.1.6 生产根同 755（Mac 亲验）→ 非 0.1.9 回归。安全面：root 仅暴露顶层目录名列表，敏感内容全在 0700 四子目录 + 0600 文件之内；runtime/ 为公开分发内容 0755 合理。runbook 将 root 列入 0700 面系 vince-pc 措辞过宽（源码树模式 python 建根才 0700）。**遗留加固项**：启动器建根链显式 0o700（下个 patch 或 housekeeping 顺带）；若误：多用户主机他户可见根下目录名（无内容可达）。
- 环境注记（Mac 侧，非制品缺陷）：Mac 全局遗留 0.1.7 CLI 劫持 `npx atlasfabric`（无 init/config 直通）——Mac 侧后续验收直连 prefix bin。
- publish 放行：workflow_dispatch run 47967907099（tag v0.1.9 + expected_sha256 比对门），registry 复核与安装冒烟结果见下节回填。

# 两阶段进度与交接

[实施总纲](plan.md) · [升级](phase-1.md) · [路由](phase-2.md)

前两阶段 SDD 规格稿已落盘，覆盖 [17 项需求](requirements.md)、[6 个设计工作包](design.md)、[17 项任务](tasks.md) 和 [17 组验收场景](acceptance.md)。各包进度见下表。每次交接按 FR、T、AC 编号关联提交与证据。

2026-12-20，基线 c0a100c，产品 0.1.49。用户已确认 D1–D4。当前交付为详细实施方案。实现认领按 PR 确认，版本按合入顺序确定。

| 包 | 范围 | 状态 | 首项验证 | PR / 证据 |
| --- | --- | --- | --- | --- |
| U1 | 版本与准入 | 只读部分已合入 | 包、进程、页面三方错位 | PR #188，main 89a1551，原件 E2E Mac 70/0、Linux 71/0，各跳过 3 项，退出码均为 0 |
| U2 | 独立执行器 | 待 vince-pc 接手 | 发起端退出、切换中断、旧版恢复 | — |
| U3 | 控制台闭环 | 待 U2 | 双击、断线重连、默认零真实调用 | — |
| R1 | 健康读面 | 待阶段一验收 | 读前读后状态相同 | — |
| R2 | 并发恢复 | 待 R1 | 同键单次试探与迟到成功 | — |
| R3 | 轨迹和兼容 | 待 R2 | 预览与历史分离、鉴权矩阵 | — |

## 2026-12-21 Mac → vince-pc 交接

用户指定 vince-pc 主写后续五包。基点为 #188 合入提交 `89a1551`。完整规格见 #186 和本目录，任务、需求和验收按编号对应。接手端核对远端 SHA 后，在实现 PR 登记 owner 和接手回执。

| 工作包 | [任务](tasks.md) / [验收](acceptance.md) | 进入下一步的条件 |
| --- | --- | --- |
| U2 | 03 遗留、04–07 | 切换前核实管理器归属、双制品配置语义兼容、跨存储迁移和回退证据。证据缺失时阻止切换。D1 确认绑定精确目标，D2 验证回退 |
| U3 | 08–09 | 断线可续查，D3 默认仅本地模拟。双端升级验收通过后进入阶段二 |
| R1 | 10–11 | 只读快照和预览无副作用，D4 仅真实请求可触发半开试探 |
| R2 | 12–14 | 验证并发单次试探、代次保护、预算与流式提交边界 |
| R3 | 15–17 | 核验历史轨迹、协议鉴权及兼容性。T-17 脱敏贯穿全部工作包 |

Mac 的 T-04 初稿已推至 `codex/upgrade-executor`，提交 `2414f6f6473f0e6d40d841bbe60d5ab00ae3725c`。仅计划绑定辅助函数和单测，缺模块时 RED，随后 node --test 通过 2/2。持久化、互斥和执行链待实现。接手时先复核 AC-03，按协作协议更新基线并开实现 PR。

## 2026-12-21 vince-pc 接手回执

基点 #188 合入提交 `89a1551` 复核一致，交接台账与远端 SHA 无漂移。0.1.50 发布收尾回执：tag `v0.1.50`@`89a1551`、Release 原件 digest 一致（730cc726…f4a0f）、publish.yml run `50817556500` success、RELEASE-PROBE 四态 PASS（②=CDN 直链传播窗旁路，registry API 面散列一致）、vince-pc 生产随升 0.1.50 全验（healthz/console 200、marker 0.1.50）。用户**整体发布预授权**：五阶段全部规划版本（U2/U3、R1–R3 及阶段三至五 C/W/S 各包，0.1.x patch 按合入序分配）——每包完成即走 PR→全门禁→bump→发布→生产随升整链，不再逐版请示。主写转移登记：U2（AC-03 复核完成，T-04 起自 `codex/upgrade-executor` 2414f6f 接手）自本回执起主写=vince-pc，发布主责与三验同步转移；阶段三至五规格（T-18–26、D5–D7）接手待审，随各包开工复核。

## 2026-12-22 U2（0.1.51）实现回执（vince-pc）

T-03 遗留复核（AC-03 五例注入已实现 precheck 单写口）+ T-04/05/06/07 全片落地：

- 模块：upgrade-plan.cjs（计划绑定，Mac 初稿）→ upgrade-jobs.cjs（任务持久化+前缀/根目录双锁+幂等键+意图落盘，零凭据明文）→ upgrade-executor.cjs（状态机全序迁移/committed 不可逆/续办只读/precheck）→ upgrade-drive.cjs（监督内核：断点续办零重放+失败四态分派+fatal 冒泡）→ upgrade-handlers.cjs（维护标志/整代备份含 WAL 边文件/受控 npm 写口/marker 核验/离线材料摘要试跑）→ upgrade-supervise.cjs（systemd unit 生成/独立状态目录/只读救援命令）
- 测试：bin 全套 **58/58**（integration 6 例：AC-07 三注入全走真实 handler 链、AC-05 fatal 续办零重放、AC-03 五例+零副作用、双锁贯穿）
- 待办：AC-05 真机 systemd 实跑（Linger 预检在案）随阶段放行双端演练执行；后续 handler 真实 npm/systemtcl 注入接线已预留单写口

### 0.1.51 发布回执（vince-pc，2026-12-22）

实现 PR #190（合入 `9b31dab`）→ 发版 PR #193（合入 `b851dd4`，四位版本位+双 CHANGELOG+排期行）。tag `v0.1.51`@`b851dd4`；GitHub Release 公开（isDraft=false，原件 sha256 `15b24868…9743d1` 与本地构建一致）；publish.yml run `51006148815` success；RELEASE-PROBE 四态 PASS（②=CDN 直链传播窗，D6 旁路经 registry API 面 npm pack 散列核验一致；④ start-then-check marker=0.1.51 净停 ok）。vince-pc 生产随升 0.1.50→0.1.51（官方 registry；stop→install→start）全验：healthz ok、console 200、marker 0.1.51、installed=running=latest、restart_required=false。AC-05 真机 systemd 实跑保持随阶段放行双端演练执行（本版不含）。

## 2026-12-22 U3 · T-08 断线续查（0.1.52 实现，vince-pc）

分支 `codex/upgrade-console-loop`（基点 4b1ceae）。FR-08 全链落地：

- **bin**：`upgrade-registry.cjs`（计划持久化+任务快照白名单投影）→ `upgrade-worker.cjs`（真实 npm runner 单写口 + runtime marker 读取 + AC-03 实时取证 fail-closed + 死主锁接管重入）→ `upgrade-supervise.cjs runOnce` 监督循环接线（评审放行前置「脱离发起端」闭合；锁冲突跳过不抢、fatal 不杀循环）→ CLI `upgrade plan|apply|status`（D1：确认串=计划标识重放，live 漂移即时拒绝；apply 前台驱动与 `--handoff` detached 交接双形态）
- **gateway**：`upgrade_jobs_view.py`（同源读面，白名单脱敏——幂等键/计划引用/本机路径/实例归属不入 HTTP 面）；`upgrade_submit.py`（POST plan|jobs：材料路径一律服务端从私有缓存派生，body 仅 target_version；同键幂等复用、计划冲突/失效/确认不符 409 明确原因；real 验证模式显式拒绝——D3 顺延 0.1.53）；GET /admin/upgrade/jobs(/<id>)；upgrade_discovery 执行器占位 blocker 摘除
- **console**：SettingsWorkbench UpgradeFlow 确认/结果/断线三视图——sessionStorage 仅存任务 ID，刷新/重连找回同一任务且绝不重发；断线退避重读（2s/4s/8s）+ CLI 同源查询指引；旧版网关 404 降级可执行本地查询指引（AC-08 三操作覆盖）；real 调用选项显式禁用（随 D3 开放）
- **测试**：bin **81/81**（新增 registry 7、status CLI 4、worker+锁接管 4、plan/apply CLI 5、supervise runOnce 3）；gateway 全套 **1774 passed+1 skipped+111 subtests**（新增 jobs view 6、jobs HTTP 5、submit HTTP 9）；console vitest **395**（新增断线续查 6）、tsc/lint/build、Playwright e2e **128** 全绿；`af-native-api-contract.md` /admin/upgrade 扩任务面 3 行登载（漏登即红门禁绿）
- **排期**：T-09（客户端复核 D3）顺延 **0.1.53**，R1–R3 与 C1–C3/W1–W3/S1–S3 等量顺延——待 #195（实施契约补充）合入后在本表落实改排
- **前置登记**：兼容证据 registry（`<jobsDir>/compat/<src>-<dst>.json`，绑定双包摘要+平台）为 precheck 硬阻断，证据由阶段放行双端演练产出；AC-05 真机 systemd 实跑保持放行项
### 0.1.52 发布回执（vince-pc，2026-12-22）

实现 PR #196（U3 T-08 + 安全复审五项收口）→ 发版 PR #197（`7566ce4`，四位版本位+双 CHANGELOG+排期移位 T-09→0.1.53/C/W/S→0.1.57–65/N/WIN→0.1.66–74）。tag `v0.1.52`@`7566ce4`；GitHub Release 公开（isDraft=false；原件下载件与本地构建 sha256 双向一致 `65fdcbc9…5cc8`，60,543,080 bytes）；publish.yml run `51031338066` success；RELEASE-PROBE 四态 PASS（②=CDN 直链传播窗 D6 旁路 registry API 面核验；④ start-then-check marker=0.1.52 净停 ok）。vince-pc 生产随升 0.1.51→0.1.52 全验：healthz ok、console 200、installed=running=latest、restart_required=false、新 `/admin/upgrade/jobs` 读面已在产线应答。本地门禁全量：bin 88/88、gateway pytest 1774+1 skipped+111 subtests、vitest 395、tsc/lint/build、e2e 128。

- **安全复审追加强化**（提交后自动复审 5 项全数收口）：①备份改受管成员镜像（与 `upgrade.py backup_data_root` 同形：成员表+WAL 成对+secrets 动态成员（oauth 不入）+manifest+原子改名+fsync；跨语言成员表机械比对测试托底；消除 jobsDir 在 root 内时的自包含递归面）②请求库三态 absent/unreadable/版本——不可读 fail-closed 阻断（schema_unreadable）③目录量测超深抛错 fail-closed（磁盘按 unknown 阻断）④createJob 注册表 O_EXCL 互斥锁（同计划不同键并发恰一份在册任务；死主锁接管；并发双进程测试）⑤实例归属双源核验（launcher.json × gateway.lock 逐项相符+活进程）

## 2026-12-22 U3 · T-09 客户端复核 D3（0.1.53 实现，vince-pc）

分支 `feat/upgrade-verify`（基点 7566ce4）。FR-09/AC-09 全链落地：

- **网关授权面**（`upgrade_verify.py`，与任务目录同源账本 verify-<jobId>.json）：POST /admin/upgrade/verify（real 即消费位——O_EXCL 先落盘后请求，二次 409 verify_already_consumed 且结果未知时明示「待复核，禁止自动补发」；synthetic 不占授权位可重复）+ POST /admin/upgrade/verify/outcome（一经写入不可覆盖——迟到结果不改写待复核判定）+ GET /admin/upgrade/verify/<id> 状态读面；授权绑定在册任务（job 缺失 404）；提交面 real 拒绝语同步更新（验证改在成功后单次授权发起）
- **CLI**：`atlasfabric upgrade verify --job <id> [--real --model --key --timeout-ms]`——默认合成验证三检（healthz + /api/status 版本对 + pools dry-run 零副作用选择），构造性零外部模型调用；--real 经授权面后对本实例（base URL 恒取 gateway.lock 回环）发无工具、max_tokens=1、单条用户消息短请求；429→rate_limited、超时→timeout（结果未知）、形态不符→failed，全部单列待复核 exit 3，不回退不补发；stdout 只输出结果 JSON（诊断全走 stderr）
- **控制台**：升级成功态内嵌 VerifyPanel——合成验证自动运行并展示「零外部模型调用」；real 面板显式勾选（费用提示）+ 密钥仅内存会话；已授权未定结果展示待复核禁补发提示且不再出授权入口
- **测试**：bin **93/93**（verify CLI 5：默认三检/单次授权回写/二次拒绝/429/超时）；gateway 新增 verify HTTP **6**（单次消费/合成不占位/形状校验/幂等不覆盖/无授权 409/404 形）+ 契约测试全绿（/admin/upgrade/verify 三行登载）；console vitest **399**（VerifyPanel 4：合成零外部断言、real 短请求单次断言、待复核禁补发、409 冲突零 /v1）；tsc/lint/build、e2e **128**
- **排期**：本包=0.1.53（T-08/T-09 拆包后的顺延落位）；R1 建议号相应为 0.1.54（排期表已随 #197 移位登记）
- **安全复审第二轮 6 项全数收口**：①CLI 发送凭据前对端身份核验 fail-closed（launcher.json × gateway.lock 双源相符+活进程+/api/status.root realpath 归属——陈旧锁/端口复用冒充面收口，冒充者零 Authorization 头测试）②密钥通道改 env `ATLASFABRIC_VERIFY_KEY` 或 `--key-stdin`（--key 兼容保留+stderr 迁移提示；argv 枚举面收口）③凭据形态串（sk-* / Bearer / 长 hex）在 stderr/stdout/账本边界统一 [REDACTED]（回显凭据测试）④控制台证据核验收紧（/api/status 须 ok 且版本精确对 target、dry-run 已定义形、real 2xx 形态不符 fail-closed）⑤outcome 回写读/判/写全程每任务 O_EXCL 锁串行化+唯一临时名（并发恰好一份先落、迟到不改写测试）⑥real 授权生命周期门（快照须 state=succeeded+terminal，非成功态 409 job_not_verifiable）
- **安全复审第三轮 2 项收口**：①对端认证升级为密码学挑战——新增 GET /admin/instance/proof（nonce 的 HMAC-SHA256，密钥=锁 token；服务器只签不存），CLI 发送凭据前核验签名（自报 root 的端口复用冒充者持不了 token → 挑战失败 fail-closed 凭据零出站；GET /admin/instance 前缀纳入契约钉）②outcome 锁改 fcntl.flock 持久锁文件（内核代持、进程死亡自动释放；unlink 型接管的 compare-then-delete 竞态弃用—— 曾致 flock 落在新 inode 序列化失效的 finally-unlink 一并修正）；Node 侧 acquireRegistryLock/acquireLocks 死主接管同步改 rename 原子接管（并发接管者恰一成功）
## 2026-12-23 R2 · T-12/13/14 故障恢复与并发验证（0.1.55 实现，vince-pc）

分支 `feat/r2-concurrency-drills`（基点 6501cc2）。特征测试路线（发现违表路径先 RED——本包结论：S3 既有保护经全矩阵演练无违例，零生产语义改动）：

- **T-12 并发演练**（`test_probe_concurrency_drills.py` 10 例，屏障含主线程同时放行）：同键到期越点并发 claim 恰一胜者（8 线程）；不同键独立准入；双键部分占用失败释放先前名额（第二键受阻/成功/失败/超时/抛错逐项——finish 只在双双取得后）；迟到成功不清除新冷却（代次保护，remaining>50s 断言）；恢复后重叠请求同时准入（放行不注册）；失败回写重新冷却；空闲推进多周期零探测调用
- **T-13 故障矩阵审计**：test_pools_forward 30+ 例已全表钉（429 Retry-After 秒/HTTP-date/非法头/超上限/超预算/二次切换、5xx 同目标一次重试+耗时扣减、401 端点冷却、404 当场终止+目标键隔离、400/422/501 终止、committed 永不重放、熔断阶梯+半开；OAuth 账号联动在 server 面既有钉）；可控时钟注入既有（monotonic/sleep 参数）
- **T-14 流式提交审计**：传输边界 committed=sent>0 + 中断原因族（client_write_failed/upstream_disconnected/premature_eof/inband_error/sse_line_overflow）已由 test_stream_accounting 等特征钉；committed 后 §6.4 不写错误信封
- **新增（全排除可知最早机会）**：health.summary[proto].earliest_recovery_ms = 冷却候选最小剩余（无冷却→null 不虚构恢复时间）；零漂移断言排除按秒递减字段并单独断言单调不增
- **测试**：并发演练 10 + health 18（含新增断言）；全量随 CI

### 0.1.55 发布回执（vince-pc，2026-12-23）

实现 PR #205（R2 T-12/13/14 并发演练与特征钉）→ 发版 PR #206（`cb3d576`，四位版本位+双 CHANGELOG）。tag `v0.1.55`@`cb3d576`；GitHub Release 公开（isDraft=false）；publish.yml run `51124987394` success；RELEASE-PROBE 四态 PASS（③ 散列 `f91d0522…10b` registry API 面核验一致；④ marker=0.1.55 净停 ok）。vince-pc 生产随升 0.1.54→0.1.55 全验：healthz ok、console 200、installed=running=latest、restart_required=false。R1+R2 收束——路由域仅余 R3（0.1.56 · T-15/16/17 历史轨迹/协议鉴权/隐私兼容）。

### 0.1.54 发布回执（vince-pc，2026-12-23）

实现 PR #202（R1 T-10/T-11）→ 发版 PR #203（`f112b1d`，四位版本位+双 CHANGELOG）。tag `v0.1.54`@`f112b1d`；GitHub Release 公开（isDraft=false）；publish.yml run `51100542984` success（服务器侧 expected_sha256 校验通过）；RELEASE-PROBE 四态 PASS（首跑 ④ 起服失败 31 试——诊断为 **/tmp inode 耗尽**（1M tmpfs 100%，tar 解包 exit 2 假失败，非制品缺陷；清理本自动化残留 327k inode 后复跑即过，教训已录 memory/tmp-inode-exhaustion-probe-fail）；复跑 ①②③④ 全齐，③ 散列 `3191e84c…81a1` 经 registry API 面核验一致）。vince-pc 生产随升 0.1.53→0.1.54 全验：healthz ok、console 200、installed=running=latest、restart_required=false、`/admin/pools/status` 新形状（pools+observed_at）在产线应答。直链 gh release download 双试 PROTOCOL_ERROR（网络抖动）——散列完整性以 publish 服务器校验+探针③ 双路径为准。

### 0.1.53 发布回执（vince-pc，2026-12-22）

实现 PR #199（T-09 D3 + 三轮安全收口 13 项）→ 发版 PR #200（`0c41998`，四位版本位+双 CHANGELOG）。tag `v0.1.53`@`0c41998`；GitHub Release 公开（isDraft=false；原件下载件与本地构建 sha256 双向一致 `2a0d6f9c…0bdc`）；publish.yml run `51064413741` success；RELEASE-PROBE 四态 PASS（②=CDN 直链传播窗 D6 旁路核验；④ start-then-check marker=0.1.53 净停 ok）。vince-pc 生产随升 0.1.52→0.1.53 全验：healthz ok、console 200、installed=running=latest、restart_required=false。本地门禁：bin 95/95（版本动态派生）、gateway pytest 1784+111 subtests、vitest 399、e2e 128。U3（T-08/T-09）全包收束；下一包 R1（0.1.54 · 健康证据 T-10）。

## 2026-12-23 R3 · T-15/16/17 路由解释与协议兼容（0.1.56 实现，vince-pc）

分支 `feat/r3-route-explain`（基点 ad70bed）。**迁前审视**：本包为 SDD 规划内路由收束包，无新增 IF 迁移面（复用既有 select_pool/pool_summary/requestlog 面）；**D2 免库评审声明**——无 schema 变更（pool_summary JSON 附加键 + rowid 读出，读沿对旧行兼容、缺键如实缺省不补算）。

### 0.1.56 发布回执（vince-pc，2026-12-23）

实现 PR #208（R3 T-15/16/17；CI product-e2e 首跑 oauth 35e+tray 36h 两格红——均不在改动域，本地 product-e2e 全绿旁证环境事件，failed-job 重跑 PASS 后合入）→ 发版 PR #209（`56f5f80`，四位版本位+双 CHANGELOG+三行分离用例桩值随 0.1.56 上移；合入 `56f5f80` 构建唯一最终 tgz，预构建与合入后重建 sha256 逐字一致=确定性验证）。tag `v0.1.56`@`56f5f80`；GitHub Release 公开（isDraft=false；asset digest `sha256:4ed85e14…61cb3`=本地构建值）；publish.yml run `51154393250` success；registry 面 integrity 一致。RELEASE-PROBE 四态 PASS（①元数据在册 ②CDN 直链传播窗→D6 旁路 registry API 面核验 ③散列一致 `4ed85e14…61cb3` ④start-then-check marker=0.1.56 净停 ok）。vince-pc 生产随升 0.1.55→0.1.56 全验：healthz ok、console 200、installed=running=latest、restart_required=false；生产空池/空请求实态下新增读面（/api/requests 行 id、dry-run 预览标注）应答正常。**排障注**：生产随升 `npm install -g` 双试 EACCES（mkdir /usr/lib）——`--userconfig ~/.ssh/npmrc-atlas` 覆盖用户 rc 后 prefix 缺失回落 /usr，补 `--prefix /home/vince/.npm-global` 显式指定即解（教训：token npmrc 与 prefix 分离，升级命令须显式带 prefix）。顺带清理 0.1.54 诊断期残留网关（pid 3711014，/tmp/diag0154）。R3 收束=路由域（R1/R2/R3）全包完成；下一包 C1（0.1.57）门槛=R3 双端验收（Mac 复跑同一组合成样本比对决策/触发次数/终态）+ D5 用户裁决。

### 0.1.57 发布回执（vince-pc，2026-12-23）

实现 PR #212（C1 T-18 计量；CI product-e2e 首跑 70-upgrade 步 28/28b 迁移钉 v7——版本位顺延钉更新 v8 后 PASS）→ 发版 PR #213（`1fa0d34`；**附改进**：SettingsWorkbench 三行分离用例桩值改动态派生自 checkout 产品版本——根治连续三轮 bump churn）。tag `v0.1.57`@`1fa0d34`；GitHub Release 公开（isDraft=false；asset digest `sha256:d4475c69…7537`=本地构建值）；publish.yml run `51233491597` success；registry integrity 一致。RELEASE-PROBE 四态 PASS（②=D6 旁路 registry API 面；③ 散列一致 `d4475c69…7537`；④ marker=0.1.57 净停 ok）。vince-pc 生产随升 0.1.56→0.1.57 全验（`--prefix` 显式指定，0.1.56 排障教训即用即验）：healthz ok、console 200、installed=running=latest、restart_required=false。C1 收束——C2（0.1.58 · 价目版本化）前置已齐（D5 裁决+两端评审）。

### D5 用户裁决（2026-12-23，vince-pc 记录）

**D5 成本边界 = 建议形：本机维护版本化价目，缺价保留未知，预算仅提示。** 用户于 0.1.56 收束后经 AskUserQuestion 明示选择「版本化价目+预算提示（建议）」；备选「只展示 Token」「按金额限流」均未采纳（按金额限流不含入 C 包范围，若未来改选须先修订 FR-19/FR-20 规格与排期——release-plan 决策边界条款）。裁决原文存本节；C 包首个 PR 附两端评审结论（altasfabric-review 整体层 + Mac 交接面）后实施。

## 2026-12-23 C1 · T-18 用量归属（0.1.57 实现，vince-pc）

分支 `feat/cost-attempts`（基点 feb4e17=#211 合入点）。**迁前审视**：SDD 规划内成本包首件；**D2 判定（评审 C1-5 采纳）**——新增 `request_attempts` 明细表（CREATE IF NOT EXISTS + user_version 7→8 有序迁移先例：事务内建表+推进+失败回滚）；存量行**不回填**（读面按无明细=未知分支，免迁移期全量解析 JSON）；requests 表零列变更 → 前一版（v7 代码）对 v8 库读/写仅涉 requests 表、未知表天然可忽略 → **不关该版本对自动切换**；回退演练判据=旧版读新数据（recent/get 正常）+ 写一条请求（request_attempts 不受扰）。

- **两端评审结论**：整体层（altasfabric-review）=**有保留同意**，Important C1-1 + minor C1-2~C1-8 共 8 项**全数采纳**（缓存分列/列缺省 0 非证据/UNIQUE+OR IGNORE 幂等语义/同事务+fail-visible/新增表+不回填/清理同事务零残留/truncated 透传/直连 ordinal 钉 1）；交接面（Mac fabric-main）=**同意实施**——四项（去重键幂等成立/直连单尝试/计量写失败零推理影响/旧库三判据含清理级联）+**两钉全吸收**：钉 A 直连行取 lastrowid 不依赖摘要回戳（实现即形）、钉 B 摘要序号**原样用不重编号**（缺序/畸形行弃账不伪造键——特征测试钉）。**前置门槛全齐：R3 双端验收 Mac 31/31 PASS（#210 comment 7967064669）**。

- **计量投影（写时）**：`request_attempts` 表（request_id/ordinal/ts/provider/actual_model/tokens_in/cache_read/cache_creation/tokens_out/usage_known/unknown_reason/truncated，UNIQUE(request_id, ordinal)+INSERT OR IGNORE）——只有 admitted=True 尝试入账（跳过不计费）；**序号原样用不重编号**（钉 B：缺序/畸形弃账）；usage_known=True → tokens 照抄（全零=已知零）；False → tokens 全 NULL+unknown_reason（流中断族=stream_no_tail，其余=no_usage_evidence）；摘要截断 → truncated=1（覆盖不全标注）
- **逐尝试用量贯通**：`AttemptRecord` 增 cache_read/cache_creation 并在 run_attempts 填充 tokens（usage 缺席=None 不冒认零）；`build_pool_summary` attempts 增 cache_read/cache_creation/provider/physical_model（读沿白名单同步）；`_pool_forward_once` usage 增缓存分列（SSE=scanner.result_detail 分列积累；responses 原生=creation 恒 0；JSON=obs.parse_usage_detail）；**失败尝试保留上游用量**（FR-18 翻转既有「失败体不采 usage」：非 200 分支在 64KB 采样内照析 usage_detail，native 直通分支同）
- **观测面**：`obs.parse_usage_detail`（usage 缺席=None=未知，区别已知零）+ `usage_cache_split`（Anthropic 分列 read/creation、OpenAI creation 恒 0）+ SseUsageScanner `result_detail`（分字段 max 积累，旧 result 口径零变化）
- **直连面**：token 证据在场行 → ordinal=1 计量行（provider/model 取行身份）；无证据行（401/no_route 等）**不投影**（未实发不冒认事件，聚合面 coverage=None=未知诚实缺省）
- **清理与可见性**：`RequestLog.forget(request_id)` 行+明细同事务删除（零残留钉）；`attempts_of`/`metering_coverage`（None=无明细·True=全知·False=有未知）/`reproject_attempts`（幂等重放原语；锁内直查计数——attempts_of 非重入锁禁互调，开发中实证的死锁点）；**计量写入=主记录后独立 try**（Mac 交接面 C1-4 定稿：明细失败不回丢 requests 行）+ `_metering_failures` 计数器+warning（fail-visible，评审 C1-4「失败必须可见」）
- **读端点**：C1 无独立读面（明细经 C3 /api/metrics/costs 聚合暴露）；metrics-dictionary.md 已登载计量语义
- **测试**：test_requestlog.py +8（AC-18 主例幂等重放/流中断与旧行 unknown vs 已知零/直连 ordinal/截断标注/forget 零残留/读沿白名单/钉 B 畸形序号弃账/AC-18 HTTP 全链——真网关 401 失败有用量+成功缓存分列 Anthropic 形 440=300+100+40）；test_parse_usage_envelope.py +4（分列四例）；test_block10_s6_provider_ledger 版本位钉随 v8 顺延；回归 pools/dataplane/metrics/stream/R3 全绿


- **T-15 历史轨迹（FR-15）**：
  - `pool_summary` v1 附加键（`build_pool_summary`）：`candidate_order`（选择代候选全序快照——decisions 序为权威，disposition=attempted|blocked|skipped+固定码 reason；无 decisions 入参时从尝试记录派生，不冒认 skipped）、`retry_wait_ms`（逐跳实际等待合计）、`total_elapsed_ms`（尝试链端到端，调用方注入）、`truncated`+`attempts_total`（轨迹上限 `SUMMARY_ATTEMPTS_CAP=64` 保首序截断）、逐 attempt 增 `wait_ms`（同目标重试前实际等待——兑现值非宣称值）与 `switch`（切换原因固定码枚举 `_SWITCH_CODES` 十值：retry_same_target/retry_5xx/prev_cooldown_skip/prev_not_admitted/prev_connect_failure/prev_rate_limited/prev_upstream_5xx/prev_auth_rejected/prev_incompatible/prev_unclassified——按当时动作表分支落码，不事后补算）
  - `run_attempts`：让位分支落 pending 归因随下一记录入账；429 同目标重试实测 sleep 时长
  - `RequestLog`：`request_id` 落账回戳（摘要内关联号=行 id，同事务回写）；`recent()` 行含 `id`；新增 `get(row_id)`；读取沿白名单扩展 + candidate_order 类型化投影 + 双层长度钳制（120 字符）
  - `GET /api/requests/<id>` 单行详情（关联号跳转数据源；受限态行骨架降级与列表同构，两态 no-store）；`_REQUESTS_ROW_SAFE_FIELDS` 增 `id`；契约文档 metrics-dictionary.md 登载两行
  - **dry-run 预览标注**：响应增 `previewed_at`+`config_revision`（零副作用语义不变；openapi schemas.yaml 同步 + schema.ts 再生成）
  - **控制台**：UsageWorkbench 轨迹展开全量新键渲染（关联号/当时代次/候选顺序/等待/切换人话映射/总耗时/截断）+ 当前池代次对照（/admin/pools revision，差异显「配置已变化」）+ 旧记录缺键显「历史未记录」禁补算；PoolsWorkbench `DryRunPreview`（预览于/代次/候选排序排除理由人话，旧网关缺省显示 —）
  - **合成案例验证**（spec §3）：A 冷却跳过、B 限流切换（Retry-After 超上限）、C 成功——候选数 3、尝试目标数 2、重试单列 0，单测逐键断言
- **T-16 协议与鉴权（FR-16，Issue #21 复核）**：`test_r3_auth_matrix.py` 18 例——本地双面模拟上游（强制 scheme，mode 外头→401 #21 实验形）枚举 **直发/池 × x-api-key/Bearer × 原生/桥接 × 流式/普通** 全格：anthropic 原生面按 anthropic_auth（缺省 x-api-key/bearer）+anthropic-version 恒发；**正向桥/反向桥按目标协议**（openai 面恒 Bearer——anthropic_auth=x-api-key 不泄漏进桥面）；401 错误映射按入站协议信封+凭据零回显（直发/池两面）；未支持组合明确拒绝（无 base→404 no_route；anthropic_auth 枚举外值写面 fail-closed）。**复现结论：Q03 契约①实现完整，修复范围=0**
- **T-17 隐私与兼容（FR-17）**：路由摘要配置面字符串写/读双层钳制；轨迹截断上限+标志；`/api/requests/<id>` 受限门与列表同构；升级记录沿既有 outcome 枚举白名单+_redact+300 上限（0.1.53 已收口，本包复核）；控制台全字段可选兼容旧网关（6 例 vitest）
- **测试**：gateway 新增 trajectory **25**（切换码 5/候选顺序 3/钳制 1/截断 3/RequestLog 7/HTTP 面 4/选择失败摘要 1/预览标注 1）+ auth matrix **18**；console vitest **410**（RouteExplain 6）；e2e **144**（route-explain 2×8 project：预览面+轨迹展开）；tsc/lint/build 绿
- **放行项对照（spec 阶段放行）**：读面零副作用（dry-run 不消费试探/不发上游——既有 R2 特征钉保留）；空闲零新增模型流量（仅读面新增，无探测路径）；同键受控试探/提交后零重放（S3/§6.4 语义不动，演练钉保留）；历史可追溯（代次快照+当时事实入账）；失败撤回路径=新增投影均为附加键，回退 0.1.55 读旧库零迁移负担



- Mac fabric-main 已审 b16e4a6，总体同意进入实施，指出监督状态目录隔离和 Linux 脱离发起端两项放行前置。修订内容已落阶段一方案，待复核。

- PR #186 的独立交叉审查覆盖升级提交点、启动写屏障、冻结快照兼容证据、可重入回退和双端事务门禁。修订已落文档，等待两端指定评审复核。
- Mac 基线 launcher 测试 27/28 通过。现有 tray 测试在 macOS 返回助手缺席提示，而用例期待 Linux 无头静默。记录为先于 U1 的平台差异。

- Linux altasfabric-review 对 1f658bc 给出放行意见，确认 D1–D4 和依赖链。确认绑定、官方 registry、回退包保留和兼容证据已补入规格。
- Linux 平台预检确认用户 manager 正常且 Linger=yes。临时 unit 在发起 SSH 退出后写入终态，随后自动回收。该证据覆盖监督生命周期预检，完整 AC-05 随 U2 实现验证。
- 启动器测试平台差异修复见 PR #187，Mac 和 Linux 各 28/28 通过。

## 2026-12-23 C2 · T-19 价目版本化（0.1.58 实现，vince-pc）

分支 `feat/cost-prices`（基点 300cc2d=#214 合入点）。**迁前审视**：SDD 规划内成本包第二件；**D2 判定**——零 schema 变更（价目在 `config/prices.json` 配置面，不入库不迁移；估值读时派生不落金额列）→ 前一版对本次改动读/写零交叉 → 不关自动切换；回退即旧版忽略 prices.json（记账面 tokens 照旧）。

- **两端评审结论**：整体层（altasfabric-review）=**同意**（无 Important）——先决两项已落规格文字（估值读时派生的措辞强化 + 区间不可变契约与 AC 改写被拒示例）；采纳 pins：②缺价只阻断非零分量（0×任何价=0）+ 三价公式、③价目 CAS 独立域（不占三域组合提交令牌）、④数值字段一律字符串形 Decimal(str)、⑤原因码枚举（usage_unknown 直通/missing_price 指名/无匹配报 input）+ 三条 AC 补充（零分量缺价/整笔缺价指名/已知零估 0）+ 边界测试固定 UTC；minor：C2-1 价目维护面本 PR 仅 CLI/API（控制台编辑面 W 块）、C2-2 币种 fail-closed、C2-3 provider/model 键与计量行同源对齐（attempts 的 provider/actual_model 即匹配键）。交接面（Mac fabric-main）=**同意实施**（PR#214 结论票）：三钉全吸收——①价目字符串定点（实现即形）②区间校验原子（校验先于 CAS 原子替换，冲突 409 零半写）③**事件 currency 取价目权威**（明细估值币种从价目在册键枚举，事件不自造币种）+回退三判据（旧版忽略 prices.json 记账照旧/计量行不受扰/事件与版本引用保留）与台账 D2 判定一致。
- **D2 落地形态**：`config/prices.json`（CAS revision，与 bindings 同则单文件锁，不占 `_ADMIN_WRITE_LOCK`）；区间（键=provider/model/币种 × `effective_from`）**左闭右开**，显式闭合区间穿插重叠拒绝（to=from 相邻允许）、开放末端（to=null）允许更晚起点接续（估值按 from 最晚命中消解——「修正=新增更正区间」的落地形态）；**已写入区间（键+起点）值不可变**（幂等携带一致值允许，改值 400；整键删除=该键历史估值退化缺价，规格明示）；价列限字符串形 Decimal 有限非负（NaN/Infinity/负数/JSON 数值全拒）；币种 ISO 大写三字母 fail-closed；时间戳 UTC 规范形 `…Z`（同形字符串字典序=时间序，匹配零解析）。
- **估值读时派生**：`pricing.value_event` 纯函数——计量行按其自身时点匹配区间，公式 (输入−read−creation)×普通价 + read×读价 + creation×写价 + 输出×输出价 /1e6（写价≠读价，C1-1 衔接；普通分量钳非负防御上游报数异常）；缺价只阻断非零分量，非零分量缺价 → `amount=null`+`missing=<价列名>`（不做部分估算）；无匹配 → missing="input"；`usage_unknown:<C1 unknown_reason>` 直通不重推导；已知零估 "0"；金额 `Decimal` 全程字符串形（`format(x.normalize(),"f")` 防科学计数形），展示层才舍入。
- **读出端**：`GET /api/requests/<id>` 明细态附 `cost.attempts[]`（逐计量行×该键在场币种各自成行——按币种独立核对；受限态不带 cost 段；C1 前旧行=空表不虚构）；`GET/PUT /admin/prices`（PUT=_guard_local CAS 全量替换，400 invalid_config issue 用户可读 / 409 revision_conflict）；af-native-api-contract.md 新族表登载 + metrics-dictionary.md 估值语义行。
- **测试**：test_cost_prices.py **20**——存储 8（往返/显式穿插重叠拒/相邻允许/开放末端接续+幂等携带/负数非有限非法形/币种白名单/批内 (键,起点) 重复拒/不可变）、估值 8（AC-19 精确 0.002/边界前原值+边界时新价/零分量缺价不阻断/非零缺价指名列/无匹配报 input/usage_unknown 直通/已知零估 0/异币种不混加）、HTTP 面 4（PUT-GET-CAS-400-409-不可变全链/跨源 Origin 403 未授权写入失败证明/明细估值 0.002 全链/usage_unknown 直通全链）；test_af_native_contract 前缀+文档双向绿。
- **复核收口**：整体层 PR#215 结论票**通过**（2 nit：clamped 显式可见 + price_version 语义澄清——449016b 吸收，估值增 `clamped` 布尔、异常用例 100/400→0.0008 钉住）；交接面 fabric-main **通过（同意合入）**（三钉逐项对码全落实；修复抽查 449016b 通过）。**交接项 T19-X1（Mac，随 C3）**：FR-19「用量未知/缺价/单位不支持分别统计笔数」的聚合面归属落 C3——`/api/metrics/costs` 逐原因计数交付；0.1.58 明细态逐行 `missing` 已可对账，聚合计数随 C3。

### 0.1.58 发布回执（vince-pc，2026-12-23）

实现 PR #215（C2 T-19；CI 四项全绿，全量网关 1885 passed/1 skipped/111 subtests）→ 发版 PR #216（`b73b126`；四位版本位+双 CHANGELOG）。tag `v0.1.58`@`b73b126`；GitHub Release 公开（isDraft=false；asset 60648205B）；**合并点重建三值逐字一致**（full `964b2d59…6a127` / tar 层 `bc80823d…83525` / 60648205B）。publish.yml run `51261257976` success（SHA256 门+原件直发+registry 复核步全过）。**流程教训（SOP 补钉）**：publish.yml 是 **workflow_dispatch-only**（无 tag 自动触发，防误发设计）——发版链必须显式 `gh workflow run publish.yml -f tag=… -f expected_sha256=…` 并**钉死该 run id** 等终态；本轮曾误把 0.1.57 的旧 success run 当本次信号（`--limit 1` 语义陷阱），probe 900s 超时是诚实信号（版本当时确未发布）。RELEASE-PROBE：①②③实质过（元数据在册/provenance 由 publish.yml 复核步确认/制品 HTTP 200 且 sha256 与验收原件逐字一致；probe 自身 ②③ 轮 404/attestation 读滞后为本机代理抖动噪声——`env -u http_proxy` 手动 curl 即通，与既往代理坑同形，处置指引「本地复核后再判」已执行）；④ 隔离装机 doctor `installed_version: 0.1.58`。vince-pc 生产随升 0.1.57→0.1.58 全验（`--prefix` 显式指定）：stop/start、healthz ok、console 200、**新端点 `/admin/prices` 在线**（`{"revision":0,"prices":[]}`）、installed=running=0.1.58。C2 收束——C3（0.1.59 · 预算提示与 /api/metrics/costs）前置已齐（C2 双票+T19-X1 交接项入账）。

## 2026-12-23 C3 · T-20 预算与核对（0.1.59 实现，vince-pc）

分支 `feat/cost-budgets`（基点 2d6b36b=#217 合入点）。**迁前审视**：SDD 成本包第三件；**D2 判定**——零 schema 变更（预算在 `config/budgets.json` 配置面；聚合读时派生不落库；`request_attempts` 窗口扫描零迁移）→ 前一版读/写零交叉 → 不关自动切换；回退=旧版忽略 budgets.json（token 预警口径原样）。规格输入=phase-3 FR-20/AC-20 + **#195 C1–C3 交接契约**（codex 执行评审，用户合入）+ D5 裁决。

- **整体层简报评审（2026-12-23）=同意**（无 Important）：四裁决点全裁——①通配否决确认；③受限面骨架=**providers 面先例**（窗口级总量计数+restricted_sections:["by_currency"]，组身份/金额/status/threshold 整组进 detail 门——status+threshold 组合可泄漏金额区间），组键序 (provider,currency) 升序 null 殿后；④窗口独立枚举不共享 WINDOW_SECONDS（展示面回退 24h 的既有消费者行为不动），**未知窗口 400**（显式预算语义静默回退会算错钱——不同则契约写明），as_of 显式可选分页/汇总共用同一截止时点。**必钉 C3-A：status 四态**——reached/incomplete/unset/**ok**（低于阈值且证据完整，不得并入 unset）。minor C3-B display_enabled 仅控台展示开关；C3-C 预算=可变现行配置（不复用价目区间不可变机器）；C3-D 逐行 value_event 直和确认；C3-E threshold=0 恒 reached。规格钉两处已落 phase-3.md C3 设计段。交接面（Mac fabric-main）复核进行中。
- **预算配置域**：`config/budgets.json` CAS 全量替换（独立域与 prices 同则；条目 (provider,currency,window) 唯一，threshold 字符串形 Decimal 有限非负、窗口白名单 {24h,7d,30d}、币种 ISO、重复拒）；`GET/PUT /admin/costs/budgets`（PUT=_guard_local，400 invalid_config/409 返回当前代——#195 契约 2）。
- **聚合面**：`GET /api/metrics/costs?window=…&as_of=…`——`pricing.aggregate_costs` 纯函数（**窗口半开 [from,to) 由函数持有**，SQL 预过滤外第二道边界；逐计量行 value_event 直和、币种取价目在册键枚举=C2 钉③）；分原因计数 T19-X1（unknown/missing_price/unpriced/unsupported_unit 契约位恒 0）；**供应方级证据缺口传播**（null 币种组笔数=该供应方所有币种组的 status 判定缺口——AC-20a「另一已配置组 incomplete」的语义根据：未定价笔归属币种不可知）；legacy_unattributed_requests（父行数−覆盖去重数，不推算）+ coverage_incomplete + metering_failures_total（C1 fail-visible 回显，新增 RequestLog.metering_failures() 读面）。`requestlog.window_cost_scan(from,to)`（窗内计量行白名单投影+**ts 出参归一 Z 形**——存储 +00:00 形跨形字典序错位防御，_sql_cutoff 同轴纪律）。
- **控制台**：UsageWorkbench「成本核对」卡（独立三段窗 {24h,7d,30d} 与顶部自然窗段分离）——display_enabled=false 只显未开启提示（C3-B）；受限态钥匙引导；detail 态分币种表（金额字符串形直显/四态徽章/未知缺价未定价分原因计数）+ 覆盖注脚（未归属旧行数）；`src/api/af/costs.ts` 消费模块。预算编辑面仍 CLI/API（W 块前限制同 C2-1）。
- **测试**：test_cost_budgets.py **18**（存储 5：往返/负数非有限/窗口币种白名单/重复键/CAS 零写；聚合 8：半开边界/AC-20a 全键含供应方缺口传播/金额精确与币种分列/unknown vs 已知零分列/缺价指名计数/旧行不归属/四态含 ok+unset/as_of 回显+组序；HTTP 5：CAS 全链/403/未知窗 400/受限骨架/detail 形状）+ AC-19a 补钉 2（写价缺失指名/读写价异价判别样本，对 0.1.58 发布码验证通过）+ console vitest **+4**（detail 渲染/display 关隐藏/受限钥匙引导/独立窗口段）；全量 vitest 414、tsc/lint 绿、契约钉绿（前缀 +"/admin/costs"+"/api/metrics/costs"，af-native-api-contract.md 两行 + metrics-dictionary.md 成本节登载）。
- **双席票收口（PR#218 复核）**：整体层=通过（2 Minor 本 PR 收+2 nit）；交接面=同意合入（前置 Important T20-X2 二选一）。C3-F/X2 同发现同修法（路线 a）已收：**顶层分原因计数改尝试级唯一分类**（unknown→1；无任何币种区间命中→unpriced；否则命中但任何视图估不出→missing_price；组级=币种视图口径不动，metrics-dictionary 写明两级差；补多币种键顶层 unknown=1 钉 + 单币种缺价顶层=1 钉 + 一币种可估顶层 missing=0 钉）。C3-G 已收：coverage_incomplete 收窄**日志覆盖语义**（legacy or metering_failures；证据缺口留组内计数+status，console 注脚拆分对齐）。nit：T20-n1 算术勘误（1800→0.0018）落 docstring；T20-n2 注释笔误修正；"*" 字面量显式拒（测试钉）。

### 0.1.59 发布回执（vince-pc，2026-12-23）

实现 PR #218（C3 T-20；CI 四项全绿，全量网关 1908 passed/1 skipped，console vitest 414）→ 发版 PR #219（`89eb95e`→合并 `143a3a9`；四位版本位+双 CHANGELOG）。tag `v0.1.59`@`143a3a9`；GitHub Release 公开（isDraft=false；asset 60670559B）；**合并点重建三值逐字一致**（full `bb22b32c…a4ff84` / tar 层 `fb17dca0…a2dd3c` / 60670559B）。publish.yml run `51301002582` success——**0.1.58 SOP 补钉即用即验：显式 `gh workflow run` dispatch（tag+expected_sha256）并钉死 run id 等终态**（SHA256 门+原件直发+registry 复核步全过）。RELEASE-PROBE：①②③实质过（元数据在册+integrity ok / provenance 由 publish.yml 复核步确认 / 制品 HTTP 200 且 sha256 与验收原件逐字一致——probe 自身 404 再现=本机代理抖动噪声，`env -u http_proxy` 手动复核即通，同 0.1.58 处置）；④ 隔离装机 doctor `installed_version: 0.1.59`。vince-pc 生产随升 0.1.58→0.1.59 全验（`--prefix` 显式指定）：stop/start、healthz ok、console 200、**双新端点在线**（`/api/metrics/costs` 完整聚合形状含 as_of/from/to/display_enabled、`/admin/costs/budgets` 默认空配置）、installed=running=0.1.59。**C 包（成本治理三件）收束**——阶段三出口待两端核对（C1 明细/C2 估值/C3 小计同组合成事件对账）；下一步 W1（0.1.60 · 六工作台 shell，前置=C3 阶段验收+D6 确认）。

### 阶段三出口 · PC 侧对账证据（2026-12-23，vince-pc；release-plan C3 步骤 3）

同组**四父行五尝试**合成事件（synth-*，`/tmp/af-exit-recon.py` 独立脚本跑真网关包，fixture 脱敏）走 C1→C2→C3 全链对账，断言全过：

| 父行 | C1 计量明细 | C2 估值（USD 视图） |
| --- | --- | --- |
| R1 | coverage=True/1，ord1 in=1000,r=400,c=0,o=100 known | **0.002**（(600×2+400×1+100×4)/1e6） |
| R2（流中断） | coverage=False/1，tokens NULL | usage_unknown:stream_no_tail |
| R3（跳过+失败有用量+成功） | coverage=True/2（跳过不计费），ord2/ord3 | EUR 视图 0.00024+0.00074=**0.00098**（写价 3 参与运算） |
| R4（无价目键） | coverage=True/1 | unpriced（null 组，尝试级唯一） |

C3 聚合直和：EUR 0.00098（unset）；USD 0.002、unknown=1、阈值 0.003 → **incomplete**（供应方级缺口传播=R2 自身+R4 传播）；null 组 unpriced=1；**顶层尝试级唯一分类** unknown=1/unpriced=1（多币种膨胀修复后口径实测）；requests_total=4=covered（legacy=0，coverage_incomplete=False）。

**出口判据成立**：C1 明细=C2 估值=C3 小计同源零重算；未知/缺价/未定价分原因可辨；回退面=旧版忽略 prices/budgets.json（0.1.56 版实机验证 requestlog v8 读写在 0.1.57 回执）。待两端出口票；通过后 W1（0.1.60）开工。

## 2026-12-23 W1 · T-21 六工作台 shell 导航与公共状态（0.1.60 实现，vince-pc）

分支 `console-shell`（基点 b8a78ea=#221 合入点；W 块判域=console 域实现线）。**D6 用户裁决（2026-12-23，AskUserQuestion 原文）**：「阶段三（C 包成本治理）已双票出口通过（Mac 59/59 PASS + 整体层通过，对账证据 #221 已合入），0.1.57–0.1.59 三连发完成。W1（0.1.60 · 六工作台 shell 导航与公共状态统一）开工前需你确认 D6 改版范围——选哪条？」→ **「推荐：保留六工作台+深链（Recommended）」**（即 release-plan 编排项：保留现有六工作台结构与深链，W1 先 shell 导航/HashRouter 参数化/公共状态统一，总览→诊断路径先验收，写面 W3 最后迁移）。出口前置核对：C3 阶段验收=双票过（#220 回执 7988875516+7989260093；#221 整体层出口票通过+F1 已落 #222）；D6=本裁决。**迁前审视**：纯控制台面（gateway 零改动预期）；D2 判定=无 schema/无网关契约变更 → 不关自动切换；回退=回退受影响视图提交时复测深链与已保存配置（phase-4 交付节）。

- **实施前评审**：整体层简报票=**同意开工**（W1-1 必钉参数维度分名 cost_window 本块纳入+非法枚举静默回退；W1-2 确认同路由保留 query+补全 face 作用域与 replaceState；W1-3 黏合钉 staleness 唯一源=块2 config_version 令牌+no-permission 消费 restricted_sections；W1-4 边角四例）；交接面评审进行中。
- **第一件已落（83695e1）**：HashRouter 参数化（path/params 拆分，兼容 RED 先行=HashRouter 9+App 2 → GREEN 15/15）；useHashQuery 独立读写（patch 合并/undefined 删键/**replaceState 防刷后退栈**+同步 setState）；navigate 同路由保留 query/跨路由裸 hash（W1-2）；UsageWorkbench 双维接 URL（`window`=主用量窗/`cost_window`=C3 成本窗，W1-1 分名+非法静默回退）；AsyncSection 六态组件（stale 唯一 staleness 源=块2 令牌经入参 W1-3①、no-permission 消费 restricted_sections W1-3②、刷新失败保留最近成功时间）；边角四例+asyncView 八态单测。console 全量 **433 passed**、tsc 净、lint 0 error。**W1 续件**：AsyncSection 在 usage/pools 的渲染层采用（现仅组件+单测）、pools 池选择接 URL、theme.css 语义变量与响应式布局、迟到响应丢弃路由级核对、弹层焦点归还、Playwright 4 视口×双主题深链走查（AC-21 全键）。

## 交接记录要求

每次更新记录日期、主写与验收端、基点和提交、PR、RED 与 GREEN 证据、测试退出码、阻塞项、下一动作。阶段放行记录双端原件校验、功能结果、发布回执和回退路径。平台跳过项单列。

实施前评审关注 Linux 启动归属与独立监督方式、兼容版本对的证明材料、账户和端点隔离范围、历史摘要容量。跨端移交遵循[协作协议](../../dual-machine-collaboration.md)。

## 阶段三至五 · 规格交接

基点 89a1551，文档 PR #189。用户指定 vince-pc 后续开发。先评审 [D5–D7 和任务矩阵](phase-3-5-tasks.md)，实施时逐包补齐主写、PR、RED/GREEN 及双端证据。

| 阶段 | 任务 | 当前状态 | 下一步 |
| --- | --- | --- | --- |
| [三](phase-3.md) | T-18–20 | 规格待审 | 核对 R3 尝试级用量与 D5 |
| [四](phase-4.md) | T-21–23 | 规格待审 | 确认 D6 和六工作台交互基线 |
| [五](phase-5.md) | T-24–26 | 规格待审 | 确认 D7 和两端字段可移植性 |

### 0.1.60 发布回执（vince-pc，2026-12-25）

实现 PR #223（W1 第一件）→ 续件 PR #224（五提交：usage 六态采用+sequenceGate/pools health 接 URL/useFaceQuery effect 化/theme 语义刻度/Drawer 焦点恢复修复+AC-21 走查 80/80；双票=整体层通过+Mac 终审通过）→ 发版 PR #225（`df99f09`→合并 `ed96e17`）。tag `v0.1.60`@`ed96e17`；GitHub Release 公开（isDraft=false；asset 60673551B）；**合并点重建三值逐字一致**（full `1ab91f76…caaf6a` / tar 层 `35c70dbd…2fa3d1` / 60673551B）。publish.yml run `51720523875` success（显式 dispatch+钉 run id）。RELEASE-PROBE：①②④实质过；③本首次出现**新形态**——直连 tarball URL 持续 404（5 试）而 npm 客户端安装路径通（隔离装机 doctor 0.1.60），字节等价改证=**registry dist.integrity 与本地构建件 sha512-base64 逐字比对成立**（npm 客户端装包即按 integrity 校验，等价于原件验收；404=CDN 边缘缓存噪声）。vince-pc 生产随升 0.1.59→0.1.60 全验：installed=running=0.1.60、healthz ok、console 200。**W1 收束**——W2（0.1.61 · console-observe 观测与诊断）按用户指示随即开工。

## 2026-12-25 W2 · T-22 观测与诊断（0.1.61 实现，vince-pc）

分支 `console-observe`（基点 ed96e17；console 域实现线）。**迁前审视**：纯控制台面消费既有读面（/api/requests、/admin/pools/dry-run），**gateway 零改动**（D2）→ 不关自动切换。整体层简报票=同意开工（W2-1 数据载体/W2-2 Important 两义分名与历史项内存态/①②③裁+M-1/M-2/W2-3）；Mac 交接面前审=同意开工六钉。

- **七步全落**：M-1 重复键差一钉（:41）；W2-2 entryState（history.state 身份+内存 Map 载荷——goBack 保选中行/reload 不恢复两例分测，AC-22 与 :42 各自钉住）；W2-1 outcome 筛选实际尝试区（face 白名单 outcome=all|failed，:41 首批示例值域，failed=既有 error 面不引入新值域；gateway 零改）；来源徽章 SourceBadge 三源（estimate 必带「按当前价目」、live 未测=待探测）；DryRunPreview 零增量钉（连续 3 次预览请求清单零推理路径）；M-2 清除筛选（本页）钮；W2-3 sequenceGate 清退（无消费方死代码）。
- **裁决分歧处置（Mac 终审）**：W2-3 清退接受——迟到写隔离由 keyed query 结构天然承担；**随行义务**：O1 [收口件] 迟到覆盖不变量行为钉（慢 day 响应迟到 resolve→视图仍 24h 数据）；O2 [发布链条件] 0.1.61 CHANGELOG 记 sequenceGate 移除注记（0.1.60 曾列交付面，删除留痕）；O3 [已落] W1-M1 终态=「清退非消费」+迟到写隔离结构性论证入账（本节即证）。
- **W2 续件义务清单（Mac 终审原文入账，收口件前置）**：①AC-22 全路径 e2e 走查 ②回返焦点兜底「原行消失时聚焦列表标题」（钉 A）③SourceBadge 消费落位=pool 采样时间+usage 三源标注（at 取**响应体时间戳**非本地时钟）④O1 行为钉 ⑤滚动保形断言。Minor：pool_summary 强转改类型引用（schema 入位后）。
- **测试**：console 全量 446 passed、tsc 净、lint 0 error；CI 四项绿。双票：整体层通过（首件可合，AC-22 e2e 与下钻入口归续件）+Mac 交接面同意合入（对码 10 文件+255/-53）。

### 0.1.61 发布回执（vince-pc，2026-12-25）

实现 PR #227（W2 首件；双票=整体层通过+Mac 终审同意合入，合入前义务 O3+台账 W2 节已落）→ 发版 PR #228（`60eef94`→合并 `1ea7d52`；四位版本位+双 CHANGELOG **含 O2 sequenceGate 移除注记**——0.1.60 曾列交付面，删除版本史留痕）。tag `v0.1.61`@`1ea7d52`；GitHub Release（isDraft=false；asset 60674141B）；**合并点重建三值逐字一致**（full `78d93966…4f9a` / tar 层 `7cc598fb…9cf25` / 60674141B）。publish.yml run `51730661990` success（显式 dispatch+钉 run id）。RELEASE-PROBE：①②④实质过；③=**integrity 对账形态**（registry dist.integrity 与本地构建件 sha512-base64 逐字比对成立；直连 tarball CDN 噪声复现不再单独取证——0.1.60 起以 integrity 对账为字节等价判据）+ 隔离装机 doctor `installed_version: 0.1.61`。**流程坑复现与处置**：gh release create 中断留 draft（release-draft-pitfall 既有预案）——edit --draft=false 转正后必验 isDraft=false，再 dispatch。vince-pc 生产随升 0.1.60→0.1.61 全验：installed=running=0.1.61、healthz ok、console 200。**W2 首件收束**——W2 续件五项义务（O1 行为钉/AC-22 e2e/回返焦点兜底/SourceBadge 消费落位/滚动保形）随即开工，完成后 0.1.62 与 W3 衔接。

### W2 续件收口（2026-12-25，vince-pc；五项义务全落）

O1 迟到覆盖不变量**行为钉**（慢 day 响应迟到 resolve→视图仍 24h 数据；keyed query 结构保证的行为级取证）✓；②回返焦点兜底（原行消失聚焦列表标题——sr-only 可聚焦锚+行为测试）✓；③SourceBadge 消费落位（at 取**响应体时间戳**：pool=observed_at/usage=to_ts/costs=as_of/requests=attempt ts）✓；⑤refetch 保形走查（滚动位置与展开队列跨 5s 轮询保留，真浏览器滚动断言；规格勘误：池队列折叠态=持久偏好带重载记忆，:42 reload 边界只约束历史项选择态）✓；④已并 O1/⑤。e2e pools+zones 162/162、console 446+tsc 净。

### W2 收口判定与排期顺延（2026-12-25，整体层拦截，vince-pc 执行）

整体层 #230 复核票两段式：代码通过**但不同意宣告 W2 全收束**——#227 票「W2 收口必含」两项（①StatusWorkbench 下钻入口本体 ②AC-22 全路径 e2e）与 Mac 五项清单漏接，两清单各管一段。**采纳 A 路径**：#230 照合随 0.1.62 发版；0.1.63=W2 收口补件（①+②，很小）；**W3 顺延 0.1.64**（排号规则）。硬要求：①+②未落前不宣告 W2 收束。**复盘入账**：跨 PR 义务清单需单一权威源——收口判定以整体层首件票原文为准重读全链票文，防清单分叉漏接。

### W2 收口补件落码（2026-12-25，vince-pc；console-observe-2 @ a2e4044）

**补件①（8588fa3）**StatusWorkbench 下钻入口本体：健康卡裸链 `#/pools` 收编为 `#/pools?health=cooling`（白名单筛选键直达，R1 pin 随收编更新）；新增异常事件卡（/api/anomalies 最近 5 条）——category model/routing 下钻 `#/usage?outcome=failed`，其余 category 显式「（X 域无下钻）」不产死链；单测 2 例（映射 href 钉+非下钻域处置），PoolsHealth R1 钉同步。**补件②（a2e4044）**AC-22 全路径 Playwright e2e（zones.spec）：真实跨工作台主链——异常卡点击→URL 带筛选键→列表只显示筛后行→清除筛选恢复全量（replaceState 移除键+history.length 不增长）→未知 outcome 值白名单清理不白屏；anomalies/requests 按需注桩余走真服。**同笔根治 ⑤ 实发 flake**：refetch 保形测试两段病根（①天然高度依赖网关数据态=桌面视口 y=0；②Chrome scroll anchoring 对轮询重渲染的 ±4px 代偿 400→396）——body minHeight 注桩+`overflow-anchor:none` 注入解耦，4×192/192 稳定。**排期并轨（对 A 路径的并轨修订）**：补件于同分支同日落码并全绿，拆 0.1.62/0.1.63 两版只增发布负担不减风险——**0.1.62=续件五项+W2 收口补件单一发版，W3 提前至 0.1.63**；W2 收束宣告随 0.1.62 发布回执落账。补件双票请求已发（整体层 altasfabric-review + Mac fabric-main）。
补件票进度：整体层补件票已到（通过+收口门①②闭合+同意合入+并轨追认）；Mac 终审三互补 Minor 已清（e167c4e：O1 waitFor 守门前移/焦点锚去 aria-hidden/refetch e2e waitForResponse）；终头 e167c4e，待 Mac 补件票+CI 尾即合入 0.1.62。

### 0.1.62 发布回执（vince-pc，2026-12-25）——W2 收束正式落账

实现 PR #230 合入 `2c0294c`（补件双票：整体层补件票 8058715939+终头增量确认 8058820319；Mac 终头票 8058894871——三 Minor 清账逐行核毕；CI 四项绿含 test-build 12m48s）。发版 PR #231 合入 `506c728`（release-review 票 8059296499：四位版本位+双 CHANGELOG+收束口径核对过，同意合入；模式偏差修正=候选三值已补登 PR body）。**候选三值**（head `4021594`）：full `4b7a6c9ec0c39ab3d662a7d784d1550d7f41537c6cd40a8c6078c2c5d60f2ddb` / tar 层 `11ffeb7e9e642dbb4e1625dee2e5779512e71fb5b9f8525c042aeacc77b1ff94` / 60674839B。**合并点重建三值逐字一致**（`506c728` 重建=候选三值，确定性重建实证）。tag `v0.1.62`@`506c728`；GitHub Release（isDraft=false；asset 60674839B）。publish.yml run `51746130468` success（显式 dispatch+钉 run id+expected_sha256 校验位入参）。**RELEASE-PROBE 四态实质过**：①registry version=0.1.62；②**integrity 对账逐字一致**（registry dist.integrity `sha512-eugU3XA7wp0F1p1xz9fVengMS48fjWoZKJQfxr24CfNzv2g7K4SfaKkuJ+nk8/v7xB9fscy5orAkKQyTlL+OWg==` == 本地构建件 sha512-base64）；③隔离装机 doctor `installed_version: 0.1.62`；④隔离起服 healthz ok+console 200+/api/status version=0.1.62。**生产随升 0.1.61→0.1.62 全验**：installed=running=0.1.62、healthz ok、console 200（实例重启于 `~/.atlasfabric` root，port 9200）。**W2 收束**：#227 票「收口必含」两项（①StatusWorkbench 下钻入口本体 ②AC-22 全路径 e2e）随补件闭合，两席终头票（整体层 8058715939/8058820319 + Mac 8058894871）为据——W2 观测与诊断阶段全收束；**W3=0.1.63 配置与操作**顺位开工。

### W3 实施落码（2026-12-25，vince-pc；console-actions @ 175db91，0.1.63 发版位）

v1.1 八钉全落：`lib/useSaveGuard.ts`（模块级注册表同步锁+待核验四分类，跨挂载存活=口径③）+ `lib/dirtyForm.ts`（路由脏注册）；Local（生效徽章 ownership/spec_match 口径+重新查询+409 三动作 env 不打印值+四分类读回+确认行）/Cloud（probe-save 双键互斥+409 清 apiKey 改现行行为+fingerprint 读回+确认行）/Settings（upgrade:submit 锁+confirm() D1 三校验=重拉 plan 比 plan_id/sha256+目标一致+expires_at 过期作废；生效行=0.1.44 六态机既有）+Shell 离开守卫（displayedRoute 解耦/nav 预拦截零地址取消/Back-Forward seq 判向 forward()/back() 撤销+自撤销守卫保留/dirty-only beforeunload）+navigate 打标+useFaceQuery 清理保 state（口径①两处 null 擦 afEntry 顺手修）。门禁：console vitest 470/470+tsc 净+e2e 2×223/223（含 actions.spec 4 链：nav/后退/刷新/注桩冲突）+lint 0 errors（2 warning=基线既有、新 lockfile eslint 显现，随台账记录）；附带修复 pools F03a 并发竞态（多 spec 并行后置首复原窗口可被读走——断言前幂等自种子）。Mac darwin 0.1.62 验收回执（8060044461 三值一致）待下一台账 PR 并记（本节即并记）。

### W3 修复轮+增量票收口（2026-12-25，vince-pc；console-actions 终头随本轮 commit）

整体层实现票（c273cd7）五阻断 A1-A5+四硬交付 B1-B4 全清（0696d4b）；增量票 C1-C3 收口（本轮）：C1 断线 e2e 并行互撞根治（端口按 parallelIndex 派生+③ stub 确定性成功+②宽容断言；全量 **240 格=30×8、0 failed** 三轮连跑，报数纪律=passed/failed 两行同读）；C2 settings-config:write 双击锁测试（reconcile 恰 1 写）+锁表行同步三写口；C3 回归入库（Cloud 脏 nav 守卫 Shell.test/Settings 脏注册 wiring 钉（jsdom File.text 桩）/A2 非法 JSON 不死锁改对可存/A3 离开后 Back 不落脏页+深链 STAY 双 e2e）。附带：F03a 自种子撤（与写用例 CAS 窗口互撞——断言 5s 重试覆盖复原窗，3×240 稳定）。门禁累计：vitest 476/476+tsc 净+e2e 3×240/240+lint 0 errors。待双席终票合入。
整体层终核通过票已落（8062569425，独立复跑 476/476+240/240 全吻合）；终核收尾三 lint 项清理（0e44197），lint 现状 0 errors / 2 warnings（两 warning 为 ConfigBackupCard/CloudWorkbench useMemo 依赖形态基线项，与 W3 无关——台账据实更正，前记「2 基线」口径=本数）。放行条件：Mac 交接面终审票+CI 全绿后合入（0.1.63 发版位）。

### 0.1.63 发布回执（vince-pc，2026-12-25）——W3 收束、阶段四（全站重设计）全收束

实现 PR #233 合入 `20b9689`（双票：整体层终核通过 8062569425——独立复跑 476/476+240/240 全吻合；Mac 交接面终头票——C1/C2/C3 全清核+A3 简化模型序列实测钉齐；CI 四项绿）。发版 PR #234 合入 `9a57a4e`（Mac release-review 票=同意发布，候选三值预登核过）。**候选三值**（head）：full `6c7e520760937477cfd605c986013c802e32e6f2f8fbe4c93b3081a7ebdba92c` / tar 层 `17839abfbee9764e60435d0ac93471e3939114b1047eb3a3c64bb6ec6cff8fd0` / 60678906B。**合并点重建三值逐字一致**（`9a57a4e` 重建=候选）。tag `v0.1.63`@`9a57a4e`；GitHub Release（isDraft=false；asset 60678906B）。publish.yml run `51768583107` success（显式 dispatch+钉 run id+expected_sha256 入参）。**RELEASE-PROBE 四态实质过**：①registry 0.1.63；②integrity 对账逐字一致（`sha512-pdqV3KMXT4wXR6zV2T67AMREcR2/kezf9ge0yY5iOn6h3S0OAkzZQp56JY8/GNjzEl0I4EnKqkF65Lz4R+qSDw==`==本地）；③隔离装机 doctor installed_version=0.1.63；④隔离起服 healthz ok+console 200+/api/status 0.1.63。**生产随升 0.1.62→0.1.63 全验**：installed=running=0.1.63、healthz ok、console 200（`~/.atlasfabric` root，port 9200）。**W3 配置与操作收束；SDD 阶段四（全站重设计 W1/W2/W3）全收束——下一阶段=阶段五 S1（profile-export，D7 用户裁决前置）**。

### D7 裁决（2026-12-25，用户弹窗原文；阶段五首 PR 前置；本行为合并去重后的唯一权威记录）

裁决原文：「你从mac端同步到linux端进行就可以，mac端已经生产使用，linux端暂时还没有。」（背景补明后裁决：跨机配置可移植 S1–S3 的传输形态）。**解析与两条结论**：① 同步方式=手动文件交换（计划推荐项采纳）；② 部署事实单向 **Mac→Linux**（源=Mac 生产机，目标=Linux 机；Linux→Mac 回向保留为后续按需扩展，不阻塞 S1–S3）。**影响面**：S1（0.1.64 profile-export）按 phase-5 设计推进，导出文件形与脱敏域不变；S2/S3 预览与应用以 Mac→Linux 为主向验证（原双向验证条款按部署事实收窄为单向+回向扩展项注记）。**收窄边界三条款**：① 真实跨机生产同步验收只跑 Mac→Linux；② 本地合成夹具/临时 root 的双向代码路径注入用例保留（不涉生产数据，防导入实现按方向硬编码——AC-26 合成环境照常）；③ phase-5.md 双向表述按此注记收窄（同 PR 落盘）。

### S1 实施落码（2026-12-26，vince-pc；profile-export 终头随本轮，0.1.64 发版位）

v1.1 六钉全落：`lib/profileExport.ts`（组装器+校验器纯函数核——五顶层键/条目级三键白名单/ID 正则+重复+小写折叠/kind 分向（组装器跳过 vs 校验器严格拒）/models 非空+条目内重复拒+fabric- 保留前缀/TextEncoder UTF-8 字节限检+恰好限值）+ SettingsWorkbench 导出卡（单读 GET /admin/profiles 快照同源/勾选→模型清单/排除说明不回显值/双禁用/超限 role=alert 不派发下载/revokeObjectURL 延时回收）+ e2e 真下载链（download 事件读落盘字节过自家校验器+排除标记不泄+**本页零写**计数取证——并行 worker 全局 revision 会被种子合法推进，不变量收敛为页级零写）。**pools e2e 结构修复（S1 实测显形；M4 修复轮定稿口径）**：种子单写者化（种子 PUT 归 light-desktop，他项目只读轮询 ≤25s——多 worker 条件 PUT 撞写用例 CAS 窗为 F03/F03a 间歇败根因）+写链移专属写池 `fabric-edit`（池名必须 fabric- 起头+enabled 必填两网关约定实证记入注释；fabric-web 全程所有项目只读——写用例与他项目断言零竞态）+F03 在专属池上 editSaveOnce（超时先 reload 查目标序——cand-down 非幂等防多移一位）+F03a 原严格序断言一字不改复原。（初稿误记 M4 前被否方案「CAS 自愈重试/断序改断内容完整」，随 0.1.64 发版 PR 据评审提醒更正。）门禁：vitest 496/496+tsc 净+e2e 5×248/248+lint 0 errors。待双票合入（0.1.64 发版位）。

### 0.1.64 发布回执（vince-pc，2026-12-26）——S1 收束、阶段五首项落账

实现 PR #236 合入 `276302e`（双票+新 head 双快核：整体层终票 8071687491+放行 8071966845——独立重跑 check-mainline exit0/`5ce84dc..024fc5a` 仅 progress.md/D7 专节唯一/496 更正确认；Mac 交接面终票 8071742791+快核 8071905216——终票延展至 024fc5a；CI 四项绿 test-build 12m16s）。发版 PR #237 合入 `4b415be`（Mac release-review 票 8072366821=同意发布，**darwin 重建一轮即绿三值与候选逐字一致**——跨平台 tar 层同 sha 实证；CI 四项绿 test-build 12m52s）。**候选三值**（head `a868eee`）：full `493d59d4fa59adf40fc31d8595610a8db46c47854567966834ee38ef0d078715` / tar 层 `86c4dc00c9604bfa692adf2e9054a58c01fb6c620148f9a56f75de400e189c52` / 60683018B。**合并点重建三值逐字一致**（`4b415be` 重建=候选）。tag `v0.1.64`@`4b415be`；GitHub Release（isDraft=false；asset 60683018B）。publish.yml run `51823070100` success（显式 dispatch+钉 run id+expected_sha256 入参）。**RELEASE-PROBE 四态实质过**：①registry 0.1.64；②integrity 对账逐字一致（`sha512-iSc9g71Hpvn3Kc8MyvUUnpfLt560uCeuPF73CFSHkmA7Vv/2wxTfcTZ+hxplQI26nyaaqDjbi44P+1a2aVA3NQ==`==本地）；③隔离装机 doctor installed_version=0.1.64；④隔离起服 healthz ok+console 200+/api/status 0.1.64。**生产随升 0.1.63→0.1.64 全验**：installed=running=0.1.64、healthz ok、console 200（实例重启于 `~/.atlasfabric` root，port 9200，tray 形态保留）。**S1（profile 导出）收束；阶段五下一项=S2（差异预览）**。随发版 PR 据评审提醒更正 S1 落码段 pools 措辞为 M4 定稿口径。

### S2 实施落码（2026-12-26，vince-pc；s2-diff-preview @ f0cc294，0.1.65 发版位）

方案 v1.2（3d97020，两链放行：整体层同意实施 8073333283+Mac J4 复核 8073365640）后 TDD 落码。**gateway**（df8acd9 RED 25 例→a4463d0 GREEN）：`config_handlers.py` 追加 S2 核（`ImportPreviewStore` 内存标识表——TTL 900s 惰性清理+容量 256+monotonic/`preview_parse` 锁外原始校验——413 按解析后 file_raw UTF-8 字节+`object_pairs_hook` 重复键拒+models 条目内重复拒/`preview_compute` 锁内五组静态归属+本地补全+changeset）+ `server.py` do_POST 路由字面（锁外解析/锁内基线；`ConfigError`→409 integrity_degraded 兜底）+ `af-native-api-contract.md` 登载（test_af_native_contract 4/4）。**console**（a34b6c9+闪败修复 f0cc294）：`lib/importPreview.ts`（组×动作表/buildSelections——added 取消=移除，澄清③）+ `ProfileImportCard.tsx`（客户端预检复用 S1 校验器不触网/seq 序号闸不取 useSaveGuard 锁——澄清②/空 rename_to 不派发预览/失效三语义/dirtyForm settings×profile-import）+ SettingsWorkbench 高级区挂载。**闪败根治**（全量并行实发）：选改名即以空 rename_to 发预览→400 卸载分组区→fill 死等元素（solo 快速自愈掩盖）；修=空值只存行态，vitest 新用例钉死。**门禁**：preview 25/25+网关全量 1935 passed 零回归+console vitest 511/511（整体层独立实测数；S1 后基线 497+本批）+tsc/lint 净+**e2e 256/256（4 视口×双主题，含 import AC-25a 前半段零写取证）**。已知边界：AC-25a 尾段（同映射再预览无差异）依赖 S3 apply，随 S3 交付；提交按钮=differs+J6 勾认门，应用链路 S3。待双席实现票合入（0.1.65 发版位）。

### S2 修复轮收口（2026-12-26，vince-pc；s2-diff-preview 终头 30d18df+顺手项，0.1.65 发版位）

整体层实现票（8074807312 有保留同意暂缓合入 R1-R4 亲跑实证）→ 修复轮 30d18df 单 commit 全清（R1 fabric- 前缀拒+合并图命名空间互斥/R2 rename 幂等 skipped_identical（AC-25a 尾段归属 S2）/R3 identical 先于 builtin+预检失败 seq 递增/R4 issues[0] 首错+e2e 三链；顺手 bool 拒/gate 补 bindings/rowsRef/方案「启用池内」）→ 整体层放行票 8075157771（**通过同意合入**：独立复跑全新 root——preview pytest **30**+契约 4、Vitest **513/513**、Playwright 8 项目 retries=0 **288/288** 零 PREVIEW_FAIL；R1-R4 核销+混合场景探针 skipped 与真实 add 并存安全）。台账数更正：前记 512 为误——以本席独立实测 **513/513** 为准（S1 基线 497+本批 16）；e2e 256 为修复轮前数，现 **288**（+32=S2 五链）。前节「AC-25a 尾段依赖 S3 apply」句作废——尾段已随 R2 归属 S2 交付。遗留顺手项（S3 顺带）：skipped_identical 命中时 differs=false 文案「空选择」改「目标已存在且无差异」；schema_version bool 拒已随手并入本轮（type 级双钉）。待 Mac 交接面终头票（30d18df 增量）+CI 绿合入。

### 0.1.65 发布回执（vince-pc，2026-12-26）——S2 收束、阶段五第二项落账

实现 PR #239 合入 `5212df9`（双票+双向延展：整体层 8074807312 有保留同意→30d18df 放行 8075157771→0b316c3 顺延 8075199209；Mac 8074670276→30d18df 终头 8075183244→0b316c3 延展；CI 四项绿 test-build 13m39s；check-mainline 40 位全 SHA exit0）。发版 PR #240 合入 `fd74a72`（Mac release-review 票=同意发布，**darwin 重建一轮即绿三值与候选逐字一致**；CI 四项绿 test-build 13m10s）。**候选三值**（head `0bcde15`）：full `00b7d31b4d0a75448b06cb9a18d9b4f8a86c7aaa8ba7e5b0da78fe9405088742` / tar 层 `a57c1c7e3eb8842a4aa8fe9ba3353ccca060c0bf17cc7ec6e15b0f85cf8ee372` / 60711134B。**合并点重建三值逐字一致**（`fd74a72` 重建=候选）。tag `v0.1.65`@`fd74a72`；GitHub Release（isDraft=false；asset 60711134B）。publish.yml run `51844337253` success（显式 dispatch+钉 run id+expected_sha256 入参）。**RELEASE-PROBE 四态实质过**：①registry 0.1.65；②integrity 对账逐字一致（`sha512-ZE4rWItxOIO/gNef1XuOf44crtuRVwmTodNxxr8Cjg1nCMai680ug3qO5DOoqoListKZ5NKeCb/Yaf5yrnBJXw==`==本地）；③隔离装机 doctor installed_version=0.1.65；④隔离起服 healthz ok+console 200+/api/status 0.1.65。**生产随升 0.1.64→0.1.65 全验**：installed=running=0.1.65、healthz ok、console 200（实例重启于 `~/.atlasfabric` root，port 9200，tray 形态保留）。**S2（差异预览）收束；阶段五下一项=S3（应用与恢复，#239 实现票已预留 S3 消费面——preview 标识取用/禁信前端回传）**。S3 顺带项随下版：skipped_identical differs=false 文案改「目标已存在且无差异」。

### S3 实施落码（2026-12-26，vince-pc；s3-apply-restore 终头随本轮，0.1.66 发版位）

方案 80151eb（整体层正式放行 8076788542+Mac 终审延展）后 TDD 落码。**gateway**（3e6a9e1 RED 15 例→f7c4e49 GREEN）：`config_handlers.py` S3 核——`apply_request`（锁内第一步幂等回执 M1/消费标记仅 CAS 后置位 N1/维护+快照活域双向覆盖+空 root rev0 门禁 503/锁内直调不持锁 write_profiles M2/写后 bindings-keys 核对 drift→written_unverified）+`status_request`（断线三分支只比 profiles 域 M5②）+`restore_request`（restored 幂等第一分支 M4①/bindings-keys 先比 409 零写 M4②/only-profiles 新 revision 提交——AC-26a 7→8→9）+任务记录两段式 `_atomic_write` 0600（M5①）+`<id>.before.json` 恢复点（M3）+`request_id` fullmatch 穿越拒（M5③）+`ImportPreviewStore.consume/consumed`；`server.py` 三路由字面（apply/status/restore，契约 gate=_guard_local）；契约三行登载（test_af_native_contract 4/4）。**console**（f1cf083）：向导提交激活（`useSaveGuard()`+`guard.acquire("import-apply")`+`withWriteTimeout`——M7② 实码形）/409 分文案（preview 类→引导重预览/revision_conflict→并发提示/post_write_drift→人工核对警示）/503 分文案（维护/备份）/断线横幅（status 挂载查最近任务——pending_reconcile 禁自动重放/恢复按钮仅 applied 态）/J9 回执明示禁用态待配置/J10 重试换新 request_id/skipped_identical 文案修正（S2 顺带项③收口）。**e2e 共享网关并行治本**（f1cf083+本轮）：AC-26 链整链自愈循环（快败 1.5s 步进+run 内唯一 fixture ID+恢复优先归零——PID 已应用先点恢复再走正常流；精确 7→8→9 断言归 gateway pytest，e2e 断言单调+内容）；零写口径=除三端点自身 POST 外非 GET=0。**门禁**：S3 套件 15/15+全量 pytest **1955 passed** 零回归+console vitest **513/513**+tsc/lint 净+e2e **296/296**（S2 48+S3 8+既有 240）。待双席实现票合入（0.1.66 发版位）。

### S3 修复轮收口（2026-12-26，vince-pc；s3-apply-restore 终头随本轮，0.1.66 发版位）

整体层实现票 REJECT（#242 comment-8078476163，R1-R5）+Mac 交接面同向票（comment-8078513179——J8/J9/J10/before.json 0600 落码形态源码抽查确认，修复勿返工）→ 修复轮单 commit 全清：**R1（P0）**：check_snapshot_coverage 活域双向覆盖重构时丢 `meta_rev is not None` 防护（已推 blob 无防护+工作树有 delta 双重事故）——防护回归+pytest fixture 显式种 pools.json（有池形态）。**R2**：_IMPORT_JOB_TERMINAL 自造集合缺 failed_precheck/recovery_required/rolled_back 三终态→`upgrade_jobs_view._TERMINAL` 同源（历史终态 job 被误判维护中=永久 503）。**R3**：_read_job 吞损坏 JSON 为 None→(record, corrupt) 元组；apply/restore corrupt→409 job_corrupt 零写（幂等闸不得被坏记录绕过）、status corrupt→200 pending_reconcile 且 GET 无写盘副作用（顺手非阻断②：pending 现算仅入响应不落盘；响应改 receipt 直出与前端类型对齐）。**R4**：request_id 生成+localStorage 落盘移到 POST **前**（断线也可 status 找回）+未知结局 status 只读核验三分支（applied→回执/failed_no_write→可安全重试/pending_reconcile→横幅禁自动重放）+post_restore_drift/request_in_flight/job_corrupt 专属文案+4 Vitest（路由式 mock 按 URL 确定性应答）。**R5**：e2e 诚实化重写——断言全部裸抛、仅 TRANSIENT 拒码（baseline_changed/revision_conflict/backup_unavailable/preview_expired/maintenance/edited_since_apply）有界重试；补 3 链（apply→读回→恢复整链/预览后并发写 409 零覆盖/恢复前编辑 409 零写）。

**诚实化 e2e 挖出真组件 bug**：apply/restore 成功后的刷新重预览带过期 selections（任务已消费 N1）→服务端按新分组校验旧动作（add→identical 必拒）→成功回执旁挂「预览失败」假警报——修=写成功后清空行选择（rows/ack）再以空 selections 预览+主链「成功后无错误警报」回归守卫。**e2e 共享 root 两契约坑**：①并发写者固定 ID 在持久 root 上为内容零变化 PUT（revision/digest 不动→无基线漂移→409 假阴性）→run 内唯一 ID+等选择变更预览响应落定再写（时序钉死）；②import 侧 pools 种与 pools.spec「内容严格相等+单写者」契约互振（替换式 PUT 抹 fabric-e2e→import 又加回→永不停振；且 UI 编辑链保存会规范化条目 enabled=false）→import 只在池表为空时种（R1 形态只需 pools.json 存在且非空，不绑定具体条目）。

**门禁**：S3 套件 **20/20**（+5：R1 有池 fixture/R2 五终态逐一放行+非终态拒/R3 三端点 corrupt）+全量 pytest **1960 passed** 零回归（720s）+console vitest **517/517**（+4 R4）+tsc/lint 净+e2e **312/312 × 2 连**（39 测试 × 8 项目=4 视口×双主题）。待双席增量复核终票。

### S3 顺手项收口（2026-12-26，vince-pc；整体层放行票三非阻断项随小 commit）

整体层放行票（#242 comment-8079918455，通过同意合入 804a28b，独立复跑 54 pytest+517 Vitest+312 e2e 零 5xx）留三非阻断项，同轮小 commit 收口：①e2e 第三链标题改准「恢复前编辑（profiles）409」+方案 AC 表「恢复前其他域更新」归属改回 pytest（bindings 编辑 409 服务端已有 test_restore_blocked_when_bindings_changed_after_apply_m4）；②corrupt-status 测试占位恒真句改真 before/after 字节对比；③_maintenance_pending 加 isinstance(state,str) 守卫（缺 state 脏文件不误判维护，+1 pytest）+前端 status 核验 unknown/诊断面不可达落人工核对横幅、applied 核验清「正在核验」警报并用 receipt 填真实计数（StatusResponse 补 receipt 类型；R4 核验测试钉真实计数「应用 2 条/跳过 1 条」）。门禁：S3 套件 55/55+vitest 12/12+tsc/lint 净+import e2e 64/64。

### 0.1.66 发布回执（vince-pc，2026-12-26）——S3 收束、阶段五第三项落账

实现 PR #242 合入 `0cbeb06`（双票+两次延展：整体层 8078476163 REJECT→修复轮 804a28b 放行 8079918455+三顺手项小 commit c1abfa6 延展确认 8080044090——增量抽跑 21 pytest+12 Vitest+check-mainline exit0；Mac 8078513179 REJECT 同向→804a28b 终头同意 00:16Z→c1abfa6 延展 00:29Z；CI 四项绿 test-build 13m23s；合入前 sync 重核+check-mainline 40 位 exit0）。发版 PR #243 合入 `67c6375`（Mac release-review 票=同意发布，**darwin 重建@9409b18 一轮即绿三值与候选逐字一致**；CI 四项绿）。**候选三值**（head `9409b18`）：full `febb144be51f854c45251a339261cf17077061908197e43af8e5055ca243c973` / tar 层 `21214c2e3111dba5d694969b348101a3642ed33ba1156a138efe2b8bf7803964` / 60733946B。**合并点重建三值逐字一致**（`67c6375` 重建=候选）。tag `v0.1.66`@`67c6375`；GitHub Release（isDraft=false 验证；asset 60733946B）。publish.yml run `51874114189` success（显式 dispatch+钉 run id+expected_sha256 入参）。**RELEASE-PROBE 四态实质过**：①registry 0.1.66；②integrity 对账逐字一致（`sha512-FT6ADXDkaHTFCSq5kleOO1XfDk/zsGrAINbBQg4pzJf1AT54PxIqoBlBLiyv1N+ABafDyx5wppcEkjWInP61pA==`==本地）；③隔离装机 doctor installed_version=0.1.66（注：publish 后 registry tarball CDN 传播滞后 ~2min，metadata 先行——以 Release 验收原件先行装机，随后 registry 直装复核通过）；④隔离起服 healthz ok+console 200+/api/status 0.1.66（隔离 root 须 `--root` 旗标——ATLASFABRIC_ROOT 环境变量不读，锁在 root 内 gateway.lock）。**生产随升 0.1.65→0.1.66 全验**：installed=running=0.1.66、healthz ok、console 200（实例重启于 `~/.atlasfabric` root，port 9200，`"tray":true` 形态保留）。**S3（应用与恢复）收束；阶段五（配置可移植 S1→S2→S3）全收束——下一阶段按计划队列开新题**。

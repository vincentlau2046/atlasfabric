## 2026-12-31 Linux 优先范围增量

- PR #256 评论 8240304495 记录用户裁决：0.1.70 优先 Linux P1、适用 K 项及 L03；Mac 本地推理专项含 M02/M03 与 R4c-c 转 0.1.71 待验，非 PASS，不降低现场证据标准。M01 资产/Metal 专项保留其后续窗口，双端通用隔离安装、同一 tar 层 SHA256 对拍及正式发布门不豁免。
- 本次先审视再设计：见 `plan.md` 范围增量；Darwin 声明失败关闭、无声明 legacy 路径已源码核对，完整兼容回归待执行。无新增生产写者、自动认领或回收旁路；若需生产代码改变先送双席设计。专项顺延不自动开启 P2。Linux L03 须记录隔离根及 daemon 边界，不对共享 daemon 注入故障；生产操作另须授权。
- **L03 私有 endpoint 子项（非完整验收）**：在隔离临时根的独立 Python 进程中清除 `DOCKER_CONTEXT`，以进程局部 `DOCKER_HOST` 指向不存在的私有 Unix socket，`DOCKER_CONFIG` 独立；实际 `EngineManager._docker_alive` 调用真实 Docker CLI `version`，错误明确指向该 socket，返回 `DockerUnavailable`。记录到的 Docker 调用仅 `version`，隔离目录条目前后相同。此为内部可达性方法的定点证据，不证明公开 stop/reconcile 的原账字节不变或完整 L03；不代表中途掉线，也未启动真实容器或连接共享 daemon。公开路径带合成租约的验证及正常对照待执行；真实中途掉线需独立环境。
- 本增量及版本位须新头双席复核；待验证项均未宣称通过。历史台账保留原时点结论，与本条不一致处以本范围增量为准。

# 本地推理首期评审台账

| 项目 | 记录 |
| --- | --- |
| v0.1 评审对象 | 方案 `b400323dcea44230b54aae943b6049345a2893ee`，基线 `3e98d0880301bdfd9b41bd4c02f871ccaca8e883`。 |
| Mac 交接面 | v0.1 通过，建议 Mac 锁恢复以 PID 和启动时间双核；P2 前登记二进制来源、版本和摘要。[Mac 评审票](https://github.com/vincentlau2046/atlasfabric/pull/249#issuecomment-8114676133) |
| Linux 整体层 | v0.1 通过，建议存量模型证据、宿主 flock、区分候选策略、环境台账及扩展契约出处。[Linux 评审票](https://github.com/vincentlau2046/atlasfabric/pull/249#issuecomment-8114777606) |
| 共同范围 | 双端 LLM、Linux 只读 RSI、Embedding/Rerank 分类与防串、两个真实引擎拟复用现有生命周期，存量并存。E01/E02 单独评审。 |
| v0.2 架构基线 | `088888da6699e404d9211f3c35dcb2e1ec853a03`。L1 分 Mac、Linux，Windows 为 Linux 分支的未来扩展。其余层按 [项目架构](../../architecture/overview.md) 使用统一契约。 |
| v0.2 初次增量复核 | `1354b6536df0b446085f5929d88b6df78ff62923` 上独立复核关闭 I1、I3–I5，I2 增补启动和旧 adopt 的并发保护。 |
| v0.2.1 双端审批 | P1/K03/M03 已补宿主锁串行与交错负例，待两端对新 HEAD 增量复核。 |
| 实施、测试、发布 | 本轮仅文档与只读环境核对。待裁决和唯一主写端确认后开实现线，按 P1–P4 送审。 |

## v0.2.1 评审意见处理

| 意见 | 处理 |
| --- | --- |
| Mac M1/M2 | P1 确定 Mac 统一内存预算账本与 PID/系统启动时间校验；P2/M01 加入二进制与模型交接硬前置。 |
| Linux L1/L2 | P2 对旧 Docker/NInfer 也记录模型证据，保留旧路由语义；P1 使用持久文件 flock，K04 验 SIGKILL 后可拿锁及存活引擎继续阻止发射。 |
| Linux L3/L4/L5 | P3 分开受管任务过滤与存量双协议规则；P2/L01 链接实查的 Linux 环境与未验兼容项；E01/E02 明示启用前裁定 API 事实源。 |
| 独立复核 I1/I2 | §4/K10 明确同根恢复旧配置与包状态，轮换账本/租约；P1/K03/M03/L03 覆盖旧入口归属与 stop 失败保留状态；v0.2.1 补齐旧 adopt 查询、核验、写账与受管启动预留的同锁串行和竞态负例。 |
| 独立复核 I3/I4 | P2/M01 固定 Mac 正式条目与预置资产契约；P3/K07–K09 增裸名、显式本地和池的零出站回归。 |
| 独立复核 I5 与建议 | K01 加固定端口、桩进程与容器名隔离预检；K06 覆盖包状态中断；清单按 ID 加入口、证据及终态字段。 |

[实施方案](plan.md) · [双端验收](acceptance.md)

### 版本预排与预授权（2026-12-27，用户确认；双席广播）

用户按两方案双票结果确认版本预排表并预授权。本轨槽位：**P1=0.1.70、P2=0.1.71、P3=0.1.72、P4=0.1.73**（若 Hint 先认领 general 则整体顺移一位，号段不重排）。预授权范围=每版既有 SOP 全链（实现票双票+CI 绿即合入→Mac 候选 darwin 重建→vince-pc tar 层对拍→tag→publish 钉 run id→probe 四态→双端各自生产随升→台账回执 PR）；发版主责=Mac。两轨动网关+控制台（general 共享线）互斥串行。不预排项：Hint 第 4 步推广决策（证据驱动另审）、本地推理第二期、Embedding/Rerank 契约。

### 实施票（feat/local-inference-p1，PR #256；vince-pc 主写）

按 plan §3 P1 段执行（RED→GREEN 分段留证；general 全局线，base=4ca22b0 开 PR 时顶点）。约束：仅 P1、不占生产 GPU、不动生产实例；发版 Mac 统筹。

- **RED-1 宿主资源锁与租约账本**（080bfc2c）：新模块 `host_leases.py`——同用户各根共用 `ownership.lock`（持久文件 flock：目录 0700/文件 0600/稳定 inode/绝不 unlink，复用 upgrade_verify.py 语义）+ `leases.json` 按资源键账本（原子替换写）。K04：跨根互斥、SIGKILL 后内核释放可接管、B 根冲突零写账零信号、预留→核验→提交（身份逐项核对）、三态占用判定（存活 busy/已退出 reclaimable/未知拒绝，liveness 可注入）。测试 `tests/test_host_leases.py` 10 例（state_dir 注入隔离）。
- **三定形点**（测试断言钉死，请双席复核；RED 阶段可低成本改判）：
  1. 锁忙退避上限 **10.0s**（超限 OwnershipBusy，重试须重读现场；upgrade_verify 先例同形）；
  2. 多设备分锁时机：**P1 单一归属决定锁 + 按键账本行**（Linux GPU UUID / Mac 统一内存单一资源域），不设每设备锁文件——设备级并行仲裁俟真实多卡并发需求另审；
  3. 预留 TTL **300s**（过期失活跃阻断；租约不受 TTL 约束——回收由三态现场证据驱动，待核验态安全）。
- **待验范围**：RED-2 device 宿主事实统一投影（K02）；RED-3 实例身份/配置指纹/运行代+发射预留→核验→提交事务（K03/K06）；RED-4 旧 adopt/stop/reconcile/卸载/孤儿收敛归一（K03）。M02/M03/L03 为真机项，代码面只备测试与证据钩子，真机执行归对应端。既有回归锚点：test_engine_manager / test_block9_s4_docker_engine / test_packs_http / test_a07_dual_root_drill / test_device / test_deploy_wizard_http。

### RED-1 复核修复（comment 8172936500；追补 K03/M03 冲突修正）

- ①账本三态：仅缺失可初始化；损坏/不可读/顶层非法→`LedgerUnusable`（LeaseConflict 子类）拒绝分配且原件字节不变；行级非法→该键拒绝分配（他键不受累、非法行原样保留）。
- ②commit 收紧：同一未过期预留+有效 holder（pid 整数∈[1,pid_max]+start_time）才晋升；空/畸形/超界拒绝；提交面零探测（os.kill 零调用断言）；now≥expires_at（含边界）→同一预留身份迟到提交转 pending_verify 留痕（已发射迟到待核验）。
- ③退避纪律：重试前查截止、休眠受剩余窗口约束（min(poll, remaining)）、到点后不再尝试获锁；clock/sleep_fn 注入+模拟时钟证明（总休眠恰等窗口无过冲）。
- ④**TTL 非空闲证据**（K03/M03 冲突修正，F4 追补票）：过期预留上新 reserve→**只读拒绝、原账字节不变、行不转态**（拒绝方零写账零信号）；pending_verify 转态权=同一预留身份迟到提交或专门核验路径（RED-3/4）。now==expires_at 跨根拒绝无写负例已补，与 A 自身迟到提交相区分。
- 测试 10→22 例全绿（12 红→GREEN）；单锁按键账本保留；K04 完整验声明收回——K03 交错及活/未知占用不发射不写账不发信号留 RED-3/4 实证。

### RED-1 复核修复第二轮（comment 8173216759 + Mac 8173326077 四建议）

- ①键缺失 vs JSON null 行区分（`key in leases`）；共用期限校验（`_finite_num`：null/布尔/非有限/负数 expires_at → 行非法该键受控拒绝，原账字节不变）。
- ②时点纪律：reserve/commit 弃用调用方 now——**持锁内采样**同基准可注入 clock（与锁期限同源透传）；299s 请求→301s 获锁按过期处置（同身份迟到 pending_verify）；reserve 时点同纪律（expires_at=持锁采样+TTL）。
- ③start_time 严格化：负数/非有限/畸形/布尔全拒，不晋升。
- Mac 票四建议处置：③replace 前 flush+fsync **随修**；④holder 白名单（pid/start_time 外键不入账本）**随修**；①PID 上限跨平台差异 **台账标注**（Linux pid_max 定界；darwin 超界 PID 经探测自然落 exited/unknown——fail-safe 不误放行，平台化收敛归后段）；②跨根期限时钟域 **台账标注**（expires_at=宿主本机 wall clock，同机同用户共享时钟域无跨机比较；单调域仅锁退避；跨机仲裁归后段另审）。
- 测试 22→27 例全绿（12 RED→GREEN；键缺失/null 行区分实测修漏）。真实身份与交错归后段（RED-3/4），未接发射路径。

### RED-2 K02 证据矩阵（F4 追补：预检/工作台消费链核实+页面回归）

**消费链核实**（已核源码）：LocalWorkbench ← `/admin/deploy/options`（platform_note 逐字渲染 testid=platform-note + native_packs 安装条目平台过滤=安装预检面）← deploy_options ← device.host_facts ← host_profile——单一事实源在网关侧闭合（工作台不直接消费 /api/gpu；gpu 面供状态页，同出一画像机制）。真实引擎资产接入（M01 登记条目/模板）留 P2。

**已跑证据**：
- 网关单测（test_host_facts.py 8/8）：单探测计数+结构探针（_probe_nvidia 退场）、同投影/理由一致、注入画像旗标同源派生、旧键集保留。
- 网关 HTTP（同文件 2 例）：/api/gpu 与 /admin/deploy/options 同一 host_profile patch 下同源、服务端平台真值（无客户端平台入参）、降级旧契约（键集）不变。
- 控制台页面（LocalWorkbench.test.tsx 15→17/17）：降级理由逐字渲染+安装预检旧契约（本机兼容集原样、darwin 条目默认隐藏）+零配置写（纯渲染零 PUT/POST）；服务端宿主真值过滤。
- 回归：test_device/test_deploy_wizard_http/全 LocalWorkbench 套件 + typecheck/lint 干净。

**跨端浏览器验收安排**（K02「经另一平台浏览器访问仍展示网关宿主」）：真双端浏览器走验收窗口执行——Mac 浏览器访问 Linux 网关（本机 9200 或隔离根实例）核对部署建议/工作台显示 Linux 宿主事实（服务端真值已由 HTTP 断言钉死语义，浏览器实测核 UI 呈现）；安排随 M/L 真机验收段（对应端执行、双端回执），P1 代码面已完成其可前置部分。

### RED-1/RED-2 复核修复第三轮（整体层票 8173522135 + F4 追补 test_packs/test_packs_http 加跑）

- ①时钟域解耦：acquire 恒单调域（lazy 解析 clock/sleep_fn 缺省）；reserve/commit 不再把账本墙钟透传给退避——入口级负例：墙钟回拨序列+锁忙 → 单调域有界 OwnershipBusy（模拟单调钟 ≤12 刻度即止）；10.1s 放锁仍拒绝（真实时钟时序：busy 先于 release）。
- ②溢出受控：int 免 math.isfinite（10**400 触发 OverflowError 实测修漏）+ _MAX_TIMEVALUE=10**12 量级区间；expires_at 与 start_time 双面受控拒绝、原账字节不变。
- ③test_deploy_wizard.py 五用例迁统一探测入口（成功有卡/空列表/非零/缺二进制/超时一一保留）；**has_nvidia 参数退役**（与画像双源并存的最后残端；HTTP 契约不变——handler 从不传参）；default 路径断言改 host_facts 单调用。
- ④K02 实质缺口：packs._nvidia_state（安装前平台键第三探测）迁 host_facts 同源——三态映射 nvidia/none/unknown 保留、失败=unknown 不抛不猜纪律保留；select_platform_key 注入面不动（真实平台键选择行为断言原样）。
- 七文件分列退出码：host_leases 31/31、host_facts 8/8、deploy_wizard 21/21、deploy_wizard_http 6/6、device 16+2subtests、packs 44/44、packs_http 24/24——全 exit=0。跨平台浏览器保持待验标注；未接发射路径。

### RED-2 分列票修复（8175161257：K02 两项 + RED-1 通过核销）

- ①缺二进制语义塌缩修复：host_facts 增加 gpu_signal 三态（present/absent/unknown）——降级路径分类探测：nvidia-smi **缺失**=确定性无卡（absent→packs "none"→linux-cpu 放行，基线语义恢复）；**探测失败**才 unknown（409 面）。packs._nvidia_state 映射 absent→none。CPU-only 放行负例（detect_platform→linux-cpu vs unknown）入测试。正常路径仍单探测（分类探针仅在降级路径触发）。
- ②test_block9_s5_catalog.py:243 漏迁点修复（has_nvidia=True→GPU 画像注入；属漏迁清单已认领，根因=迁移巡检以 grep has_nvidia 为界但未全量跑受影响套件——处置：推前本地全量 pytest 成为固定门）。
- 全量网关 pytest（现树）：**2021 passed / 1 skipped，exit=0**（748s）。
- 待验项维持：安装预检/工作台/跨端浏览器（验收窗口）。

### 汇总票修复（8175594796 两阻塞 + Mac 8175788371 + F4 语义警示）

- ①device.py 采集点修正：概览成功空清单恢复旧画像 state 语义（degraded，公开 API 不变）；分类改在**原 Linux 采集点**保存（wrapper 原位记录 --query-gpu 结果），取消降级二次 -L（失败路径恰一次探测）；Darwin 失败零 nvidia-smi 调用（no_tool 不适用，恒 unknown）。
- ②gpu_signal 四态收口：**present**（ok+有卡，含有卡后 holders 失败——概览已定事实不误判 no_tool）/**none**（成功空清单——确定性无卡）/**no_tool**（工具缺失含 PATH——包选择信号，不证明物理无卡）/**unknown**（非零/超时/解析失败——409 面）。none 与 no_tool 均保持 CPU 包兼容且**不得作为资源回收依据**（Task 3 硬约束扩充）。
- ③真实调用链对照：detect_platform→admit（缺二进制→linux-cpu→CPU 包 allowed；unknown→platform_unverified 拒绝）入测试；Linux 降级单探测负例（调用数==1）+Darwin 零 NVIDIA 调用负例入测试。
- ④Mac 票：HostFactsHttpTest 修订——Linux 场景显式固定服务端 OS/架构+画像（platform patch，任一宿主可复跑）；独立 Darwin 场景（原生文案+统一内存预算+降级零 NVIDIA 调用）；**免 mock 自证宿主真值断言**（平台=真宿主、旗标⇔画像⇔note 三面自洽）。
- ⑤F4 语义警示落地：信号值 absent→**no_tool**；文案「按无 NVIDIA 工具链处理（不证明物理无卡；不用于资源分配）」；越权核查=零（host_leases 零引用）。
- 七文件分列退出码全 0（host_leases 31/host_facts 18/deploy_wizard 21/deploy_wizard_http 6/device 16+2sub/packs 48/packs_http 24）；**全量网关 pytest 2030 passed/1 skipped exit=0**（731s）。待验项维持：安装预检/工作台/跨端浏览器（验收窗口）。

### 增量票处置（8176462286 两阻塞 + 链测审计修订）

- ①正向信号判定收紧：present 按「概览 rc=0 且**解析成功 GPU 记录数>0**」——classifying_runner 原位 CSV 4 字段数值纪律（镜像 _query_gpus：逗号切分≥4 段且 1/2/3 段可 int）逐行计数；畸形非空文本 records=0 → 新分支落 unknown（seen+rc0 但不可解析），不因原始行数误判有卡，也不算确定性无卡。
- ②在场/占用未知分离：present 分支先于 unknown（records>0 优先），reason 尾「占用未知归租约面」；holders 失败只丢占用细节不丢平台事实。信号三句定位入台账：no_tool=不证明物理无卡、none/no_tool=不用于资源分配、占用未知归租约/发射面（Task 3 硬约束）。
- 消费端同源：deploy_options 增 **facts 注入口**（signal=present 恒驱动旗标/note；host_profile 注入转 legacy 面从画像派生）；packs._nvidia_state 改 signal 驱动映射（present→"nvidia"，holders 失败不翻转平台事实）。跨消费端断言 test_present_with_holders_failure_cross_consumers：同 host_facts 下 deploy_options 旗标/note、packs._nvidia_state、detect_platform 三面一致。
- 链测审计修订（F4：mock _nvidia_state 仅证后半段）：test_detect_platform_to_admit_cpu_pack_chain 改**底层 subprocess.run 注入**（device 层），host_facts/_nvidia_state/detect_platform/admit 实码全链；三类对照（成功空清单→none→linux-cpu→放行；工具缺失→no_tool→none→放行；非零→unknown→拒绝）各断言探测恰 1 次/调用，链上 host_facts 独立调用 3 次×1=3（4 即二次探测回归）。
- 七文件分列 exit=0（host_leases 31/host_facts 20/deploy_wizard 21/deploy_wizard_http 6/device 16+2sub/packs 48/packs_http 24）；**全量网关 pytest 2032 passed/1 skipped/111 subtests exit=0**（736.88s）。待验项维持：安装预检/工作台/跨端浏览器（验收窗口）。两项核销前不接 RED-3（约束维持）。

### RED-3 发射事务（plan §3 P1 发射预留→核验→提交，K03/K06）

**放行**：K02 两阻塞经整体层票 8177228321 核销（独立七套件 159p+注入矩阵）、Mac 第六/增量票（8177504733 @4fa5b7d darwin 179p/1f，唯一失败=链测平台固定面）同意进入 RED-3；F4 放行并修正失败处置定形。

- **序列**（plan.md:55，launch_txn.launch）：锁内预留（实例/端口/运行代，host_leases.reserve）→ launcher 发射（决定锁外——预留行即窗口占用证据）→ 重取锁按预留身份核验提交（host_leases.commit：PID/启动时间/运行代→运行租约）；之间预留持续有效（TTL 300s，过期=失活跃阻断非空闲证据）。
- **失败处置定形**（F4 修正 plan.md:55/acceptance.md:22——launcher 异常≠未发射）：仅 `LaunchNotStarted`（契约：确定未创建运行对象才抛）且仍为本次预留可撤销（cancel_reservation 同身份 reserved 行移除，资源立即可再预留）；已创建后抛错/超时→同身份转 pending_verify(launch_failed_after_spawn)、原异常传播不吞；证据形状不足→pending_verify(identity_insufficient)；标记写不进→原预留仍阻断、不掩盖原始异常（_mark_pending 尽力而为+如实返回）。B 面对预留/租约/待核验：零写账零信号（launcher 零调用断言入测）。
- **核验面**：resolve_pending 同身份三态（alive+holder 形状完整→晋升租约 / exited→回收——核实旧代结束才可回收，回收不改新代（gen2 重预留断言） / unknown 或 alive 但形状不足→零写保留阻断）；reconcile_pending 他根核验（K04）：过期预留/待核验按现场三态（alive busy 零写 / exited 回收 / unknown 零写），活跃预留与租约恒 busy 零写（**lease 行处置归 RED-4 接线段**——边界），无记录 no_record、非法行 unknown 零写。
- **实例身份**（plan.md:51）：canonical_fingerprint 与 engines._spec_fp 同源（canonical json sha256 前 16 位）。Ruling：暂两处实现+测试互证（engines 接线时收敛共享 helper，避免 engines↔launch_txn 循环依赖）——错则指纹漂移，代价=换代判定不一致，由互证测试钉住；实例记录持久化（原子写+fsync+0600、损坏拒绝原件不变、bump 返回新 dict 原件不可变）。
- **RED-1 nit 随手**（分列票 8175161257）：①_save_leases replace/写盘失败清理 tmp 不泄漏（泄漏负例入测）；②acquire_decision_lock「到点后不再尝试获锁」按字面成立——含入口首尝试，timeout_s≤0=入口即拒零 flock 尝试。Ruling：timeout 语义收严为「到点即拒」，现无调用方依赖 0 值（try-once 需求届时显式另设参数）——错则 0 值语义误用，代价=立即拒绝而非尝试，注释与测试已钉。
- **Mac 六票三建议**：①deploy_wizard 死导入 subprocess 删除；②facts/legacy 双路漂移钉（同源画像两路 platform/note 逐字一致——legacy 面改动不得偏离事实层判定）；③test_release_after_deadline 换注入钟逐刻度（cur==10.0 零过冲+截止后零 flock 尝试；省 10s 真实睡眠，生产上限不放宽）。
- **Mac 增量票 8177504733（链测平台固定）**：首版 platform.system/machine patch 不覆盖 device.py:247 的 `sys.platform` 直读（F4 只读复跑 darwin 模拟实测 `unknown != none`）；修=chain() 内 `_patch(sys.platform,"linux")+machine patch` 覆盖整链（含 _nvidia_state/detect_platform 内部裸调），真实中层+3 探测断言+Darwin 对照保留不跳过。本机 darwin 模拟 RED→GREEN 复跑在案（/tmp/af-p1-darwin-sim-*.log）；**Mac 实机复跑待新头，跨端不报已修**。
- 验证：四文件 127 passed exit=0（launch_txn 23/host_leases 34/deploy_wizard 22/packs 48）；**全量网关 pytest 2059 passed/1 skipped/111 subtests exit=0**（740.96s，r9 树变更废弃后重跑）。待验面维持：跨端浏览器/完整预检/工作台同源/整版验收。

### RED-3 分段票修复（整体层 8178444674 两阻塞 + Mac 票 8178517219 nit）

**放行面**：Mac @0ff788a 交接面票 8178517219 **通过**（非整版）；整体层分段票暂不通过两项小修；F4 读码确认并补语义（证据形状门先于 liveness；清理失败只附加不改异常类型/traceback；不将「确定未启动」变成回收或清除未知占用）。用户新裁决入账：0.1.70/P1 照常整版验收发布，发布后 P2 暂停不自动开工（Mac 默认 ~4B SOTA、vince-pc 用 AtlasInfer 默认模型）；本轮不开始 P2 代码或推荐。

- **①清理路径异常掩蔽**：launch 内清理失败**只附加 `__notes__`**（PEP 678），原始异常类型与 traceback 原样传播——cancel_reservation 失败→「预留撤销未完成（行保留仍阻断，不转回收）」；_mark_pending 改**绝不抛出**（锁获取/读账/写盘全在保护内，fd=None 模式+release 守卫），未标记成功→「pending 标记未完成（原预留仍阻断）」。负例三连：LaunchNotStarted+账本炸、post-spawn+账本炸、post-spawn+锁忙——原异常均保留、行均 reserved 保留。
- **②迟到提交丢 holder**：host_leases.commit 迟到路径将已过形状校验的 holder 白名单持久化进行内；resolve/reconcile 证据归并 `_resolve_evidence`：显式入参优先、**仅无入参才回退行内 holder**、形状门先于 liveness（无有效证据=unknown 零写、**liveness 零调用**——注入判定也不得无证据回收，任意行内值不交 os.kill）。语义收严联动：resolve/reconcile 的「exited 回收」用例补有效 holder 入参（原 holder=None+注入 exited 不再构成回收证据）；resolve 畸形入参=unknown 零写（原「blocked」态并入 unknown）。负例：无证据+liveness 注入 exited→unknown 零调用零写；行内畸形 holder（形外 PID）→unknown 零写。
- **Mac nit**：save_instance_record 裸文件名（无目录段）跳过目录创建/改权（makedirs("") 炸、chmod cwd 越权副作用）——负例入测。
- **点核票 8179127039 单处小修**：无效 holder 分支捕获 _mark_pending 返回——标记失败时异常文案如实注明「pending 标记未完成（原预留仍阻断）」，不再谎称「已转」；负例=标记失败（账本炸）→文案与实际行一致（reserved）且零回收。**运行范围如实列明**：本单推送前实测=四域分列 135 passed exit=0（launch_txn 30/host_leases 35/deploy_wizard 22/packs 48）+ 全量 r11 后台补跑（RED-4 前固定门必绿，见下行）；两阻塞核销+一处放行（8179127039，独立八套件 193p/2sub）。
- 验证：四文件 134 passed exit=0（launch_txn 29/host_leases 35/deploy_wizard 22/packs 48，RED 5 失败实测后 GREEN）；**全量网关 pytest 2066 passed/1 skipped/111 subtests exit=0**（733.21s，r10）。Ruling：无有效证据不构成回收/晋升证据（含注入 liveness）——错则无凭据回收活占用，代价=资源被错误释放，测试钉死 liveness 零调用。
- **点核放行（05432ac）**：整体层 8179210868 单处通过、**RED-3 段全部收口**（独立八套件 194p/2sub）；r11 全量 **2067p/1s/111sub exit=0**（746.42s）+ CI 四项全绿（test-build 13m30s）双门齐，**RED-4 开工**（旧入口归一/lease 行处置/PID 双核+容器身份/K03-M03-L03 交错负例；真机分端证据另列验收窗口，适配器注入证据不作 M02/M03/L03 真机验收）。用户新裁决（12-29 再次确认）：0.1.70 走完整版验收发布后**暂停 P2**，不自动开工。

### RED-4 R4a：设备/持有者/回收证据契约（分段裁决后拆段，零接线）

**边界裁决**（实施席上报→双席定形，ping-inbox+PR 票 8179641916/8179669896 在案）：T1 原设计「host_facts 派生首卡 UUID」被 RED 阶段否决——①自动选首卡不构成与实际发射设备的绑定证据（多卡宿主保护错对象）②PID-only 回收不满足「核实旧代结束且资源可用」。整体层六边界+两收紧：资源键=spec 声明设备身份禁自动选卡；回收=旧实例退出与资源可用**两独立证据同时成立**（单探针不足）；**生产缺省路径连注入 exited 也不得回收**（测试 seam 保留）。RED-4 拆 R4a（契约+失败关闭负例，零接线）→ R4b（发射链）→ R4c（回收 verifier+旧入口归一）逐段送审。

- **①spec_device_key**：uuid 直声明与整数 index 分开解析；index 只认有界采集记录（`--query-gpu=index,uuid --format=csv,noheader` 恰一次），nvidia-smi 行号不当 Docker device/CUDA 序号；映射缺证/重名（同 index 多记录）/空声明/畸形=unknown 拒发射；**无声明不得默认首卡**（GPU 宿主反例：探测零发起键 None）。normalized 含规范化 selector 类型+值（R4b 接线随实例身份落账、进指纹）。
- **②selector 贯穿**：指纹含设备声明（改设备即改指纹，spec_fp 全 spec 哈希）；`binding_in_launch` 失败关闭——docker `--gpus device=<key>` 两形或 `CUDA_VISIBLE_DEVICES` 精确单值，缺位/错设备/首卡代替全 False。
- **③holder 双核**：holder_verdict=PID+系统启动时间（/proc stat 字段 22，可注入）；PID 复用（同 PID 异 start_time）→ unknown；形状非法/探测失败 → unknown——缺省 PID-only 不构成完整回收证据（RED-3 resolve/reconcile 接线约束，API 形状不变）。
- **④容器身份**：container_verdict=ID+af.managed/af.instance/af.generation 标签+端口；缺任一/mismatch → unknown（容器孤儿零信任；外部无标签容器不误伤）。
- **⑤独立资源可用**：resource_available_verdict=≥2 独立探针全 True 才 available、任一 False=occupied、任一 None/单探针=unknown；gpu_signal none 单独不构成空闲证据（TTL 非空闲纪律同源）。reclaim_verdict=instance exited **与** resource available 同时成立才 reclaimed。
- **⑥生产禁回收闸**：default_reclaim_guard allow_reclaim 缺省 False——注入 exited 也不删行（reason=production_verifier_incomplete）；测试 seam=显式 allow_reclaim=True。
- **Mac 设计票 8179757548 增补**：①binding_verdict 载体枚举入契约——进程形 CUDA_VISIBLE_DEVICES、docker 形 --gpus device（两形）与 NVIDIA_VISIBLE_DEVICES，均精确单值=键；断链判据=载体在但值非本键或语义代词（all/void/裸序号/他设备）→ broken（单一权威载体错键即断，即便另有载体 bound）；零载体=unverifiable 不猜；binding_in_launch 仅认 bound。②external_occupancy_verdict——无受管行但 legacy/external compute 占卡 → occupied（**分配与回收都拒绝、无受管行不豁免**）；空观测=clear；观测失败/畸形=unknown（资源可用合成须并入其 clear）。③发射后断链残留只阻断留证、不杀未核对象——R4b/R4c 接线行为，运营面解除路径入台账（接线段执行）。④index→UUID 映射边界（重名/缺证/行号不作序号）已并 spec_device_key。
- **R4a 分段票修复（整体层 8180466803 三处合同门小修，单提交）**：①container_verdict 增 **expect_port 比对**（错端口/缺 expect=unknown——修前同 labels 任意端口 verified 探针实锤）；②external_occupancy managed_pids 非 list/tuple/含畸形项/缺键=形状非法即 unknown（compute=[] 也不得 clear 吞畸形观测）；③resource_available **确定 False=occupied 先于 unknown**（与文档统一——修前 {False,None} 落 unknown）。
- **R4c 强制项（入账，接线段执行）**：①生产模块**不得出现 allow_reclaim=True 字面调用**（R4c 静态断言钉住）；②launch_txn 旧 exited→删行路径（resolve_pending/reconcile_pending 注入 liveness 面）改 reclaim_verdict 合成，并声明 API 兼容处置——测试 seam 保留（显式注入），生产缺省面恒 default_reclaim_guard（禁回收）直至完整 verifier 接线；③基线 origin/main 前进至 b70914f（#258），R4b 前 merge+check-mainline+受影响套件复验。
- 验证：契约+三域 107 passed/2 subtests exit=0（device_contract 24/launch_txn 30/host_leases 35/device 16+2sub，RED=ImportError 实测；Mac 票增补后契约 33）；**全量网关 pytest 2100 passed/1 skipped/111 subtests exit=0**（738.78s，r12 重跑）；分段票修复后五域 139p+2sub exit=0（RED 6 实测）+合并树 r13 **2103 passed/1 skipped/111 subtests exit=0**（738.34s）+check-mainline exit=0（2fb2f85 含 b70914f）。UNIFIED_MEMORY_DOMAIN="darwin-unified-memory"（R4b 消费）。

### RED-4 R4b：发射链接线（声明选入受管形；legacy 逐字不变）

**开工门**：Mac 同头票 8181197215 + CI 四项绿（c7304e6，test-build 13m32s）+整体层修复轮通过（8181016240）。F4 相容读法确认：无声明→legacy 原路径，device 声明选入受管形；两钉=①carrier 就投影裸 UUID（gpu: 前缀仅内部资源键）②binding_verdict 权威面分形（容器双载体合法映射）。

- **Slice A（进程形）**：`_start_managed`——normalized selector 入实例指纹（实例记录 `<root>/data/engine-instances/<id>.json`，instance_id 稳定+运行代每发射递增；launch_txn 原子形）；env 载体投影**裸 UUID**（CUDA_VISIBLE_DEVICES 精确单值）；断链前置（构造终形 binding_in_launch 不 bound→LaunchNotStarted 撤销预留）；绑定冲突（用户 env 与声明不一致）→ 拒发射不静默覆盖；launch_txn 事务 reserve→spawn→commit（holder=PID+/proc stat 22 双核，device_contract.stat_start_time 公有采集面）；uuid 直声明零采集面触碰（负例）。
- **Slice B（容器形）**：`_start_docker_managed`——`--gpus device=<裸值>` 替换 gpu_role 的 `--gpus all`（声明选入覆盖）+受管标签（af.managed/af.instance/af.generation/af.device）；断链前置同形；run 失败=LaunchNotStarted（撤销预留，零容器零账）；StatePid/start_time 不可读=已创建失败→pending_verify 阻断留证、**容器保留不杀未核对象**（rm 零调用断言）；就绪门失败=rm 容器+同身份 `release_lease`（新增：自有回滚/stop 面最强退出证据，他身份/非 lease 行零写）。
- **stop/回滚租约对齐**：stop 两分支（already_stopped/kill 后）对带 device_key 的 entry 同身份释放租约；回滚路径同。
- **binding_verdict 分形改造（R4a 契约修订，F4 预授权）**：carrier 值=裸 UUID（selector_value 投影）；form=None 自动（argv 含 --gpus→docker）/显式；docker 形权威=argv --gpus（容器内 NVIDIA_VISIBLE_DEVICES runtime 注入序号=合法共现不断链；nvd 在而 --gpus 缺=断链）；process 形权威=CUDA_VISIBLE_DEVICES（nvd 非权威面，在而 CUDA 缺=断链）。R4a 契约测试同步改投影形。
- **Ruling（声明选入解释）**：无声明=legacy（不入受管形故无「无声明拒发射」面）；受管形内声明畸形/映射缺证/重名=拒发射——与 F4「不必新增强制声明策略，留真机 AtlasInfer/Metal 模板」一致；GPU 框架硬性强制声明策略留真机模板段。**Ruling（键形投影）**：carrier=裸 UUID、账本键=gpu:<uuid>——错则真实 CUDA/Docker 拒收载体值，投影测试钉死；darwin 统一内存域键消费归 M02 真机段。
- 验证：wiring 10 例（进程 6+docker 4）+契约 39 全绿；受影响七套件 219p+2sub exit=0；全量 r14 见下行。

### R4b 停止条件票修订（F4 8181999483 + 整体层 8182027647 + Mac 8182291301，WIP 前版被推翻重做）

**修订要点**（中检 WIP 不作验收；r14 作废未推）：
- **范围收缩**：stop 接线与 lease 删除全部移出 R4b→R4c；`launch_txn.release_lease` 原语**整体移除**（Mac 冻结「不留可调用死路径」——含私有形；静态零调用核验=全仓 0 提及）。就绪失败专属回滚事务随移除：**过渡期就绪失败=不 kill/不清账/不删租约**——对象/声明/账本/租约全保留（lease 恒活跃阻断），统一 `pending_reclaim` reason_code（stop 守卫/reconcile 文案/卸载收敛 error/就绪失败 EngineOpError 五处同词汇；legacy 返回兼容不变）。回收归 R4c 完整 verifier。
- **受管对象旧入口阻断**：stop（code=pending_reclaim 409）、reconcile 进程面（managed_deferred 跳过清账）、reconcile docker 面（实例记录在=受管→跳过孤儿收编）、`converge_orphan_uninstalls`（managed→failed+pending_reclaim，plan 四元组带 error）——声明/账本/租约保留，legacy 对象逐字不变。
- **占用闸锁内事务**（F4 钉：采样→reserve 同一决定锁）：`host_leases.reserve` 增可选 `validator` 回调（持锁后写账前调用，只读有界核验，抛 LeaseConflict→零写拒绝）；锁外采样仅优化（fast-fail），**持锁内必须重采样**闭合 TOCTOU；barrier 负例=B 在采样与预留间抢占→A 拒零写 launcher 零调用；legacy reserve（validator=None）语义不变。
- **提交前现场证据**（构造 env≠现场证据）：进程=compute-apps 注入探针核 pid→uuid≡声明裸值+外部占用 clear；容器=inspect 全字段核——完整 64-hex Id≡run stdout、State.Running/Pid、Config.Labels container_verdict（instance/generation/port）、**HostConfig.DeviceRequests 与目标 UUID 唯一对应**（af.device 标签仅辅助不替代）、HostPort≡声明端口、holder 双核、现场占用 clear——任一不足→pending_verify 阻断留证。
- **创建未知不 cancel**：DockerUnavailable/run 非零/inspect/compute 异常≠未创建——一律 post-spawn 阻断（pending_verify，容器保留不杀未核对象）；仅构造终形断链这类可证 pre-spawn 才 LaunchNotStarted 撤销预留（静态面：engines 3 处全在断链前置）。
- **R4c 强制项结转**：allow_reclaim=True 字面调用静态断言（本轮实测生产模块零调用，仅 device_contract docstring 提及）；lease 删除在 R4c 完整 verifier 内实现；Mac post-spawn 默认 pending（无临时端口/内存空闲判据）。
- **验证**：wiring 23 例（进程 12+容器 11，含 barrier/锁内 unknown/现场漂移/ID-标签-DeviceRequests-HostPort 各阻断/run 失败与 daemon 掉线阻断/就绪失败全保留/stop-reconcile 阻断）+受影响八套件 234p+2sub exit=0；全量 r15 见下行。
- **r15 边界 flake（点名+test-only 稳定化，随段）**：`test_pools_dataplane.py::PoolDryRunHintTest::test_hint_preserves_response_shape_and_zero_side_effect`——两次 dry-run 跨秒时 hint 内 `evidence.previewed_at` 各自取时点致整 dict 不等（r15 实证 1 failed/2128p；与 R4b diff 无关，单测隔离恒过）。修=稳定性比较剔除 previewed_at 时点字段（投影确定性意图不变，shape/零副作用断言全保留）；test-only 不触生产。全量 r16（flake 修复验证）**2129p/1s/111sub exit=0**（748.54s）；docstring 漂移修正后最终树 r17 **2129p/1s/111sub exit=0**（746.86s）。

### P2 模型差异化与开工闸门（2026-12-29，用户裁决）

- **Mac 默认**：算力效率优先，仅选约 **4B 参数的当代 SOTA 聊天模型**，经 llama.cpp/Metal 实机选型；未登记具体 GGUF、量化、来源和摘要前不得发射，不杜撰具体模型名。
- **vince-pc 默认**：采用所选 AtlasInfer 制品/接入流程的默认模型，L01 核对其版本、served name、资产摘要和真机就绪；不套用 Mac 的 4B 限制。
- **顺序**：0.1.70/P1 按原预授权完成整版发布，**发布后停止，不自动开工 0.1.71/P2**。P2 的具体资产、模型选择与默认推荐以本增量为基础复核，实施开工须后续确认；P3/P4 不因 P2 暂停而提前开工。

### R4b 阻塞修复轮（整体层 8184042132 三项 + 补充票 8184093922 六项 + Mac 8184409413 两项，单提交）

**整体层三阻塞**：①占用闸/现场证据按**目标 UUID 过滤**（`row.get("uuid")==value`，同 PID 多 GPU 行按行计——他卡占用不阻断本卡；正反例齐）；②容器形 `launch_txn.launch(validator=…)` 接入锁内重采样（barrier 同形）；③`is_managed_object` 统一判定（entry.device_key ∨ 实例记录在；**记录不可读=阻断非忽略**；记录与 entry 身份不符=阻断不自动接管）——stop/reconcile 进程与 docker/adopt 顶部守卫/孤儿卸载收敛/睡眠面全部走它（adopt 写点③重写后仍被记录面阻断，交错负例在）。

**补充票六阻塞**：④UUID 语法白名单 `is_valid_device_uuid`（canonical `GPU-8-4-4-4-12 hex`；代词 all/void/裸序号/MIG 标识/gpu: 前缀形/旧 fixture 值全拒；**index 解析返回值同白名单**，非 canonical（如 MIG-*）→ index_unresolved 拒发射）——uuid 分支接入 spec_device_key；⑤缺省 compute 采集器非空行畸形（短行/非整数 pid/**空 uuid 列**）→ None（unknown），不静默 continue 误判 clear；⑥现场证据**有界重试窗**（attempts=5/poll=0.2/sleep_fn 注入；definite mismatch 与目标卡外部占用即断不重试；absent/不可观测窗内重试，窗尽未证→RuntimeError 阻断留证；窗≤预留 TTL 量级）；⑦进程 launcher `Popen` 同步 OSError→LaunchNotStarted（可证 pre-spawn，预留撤销零账零进程零 entry）；⑧docker 阻断面改真异常类 `LaunchEvidenceUnknown`+`_block` 工厂（修 `except _block` TypeError 死捕错）；inspect rc≠0/异常**原始 stderr 诊断保留**；⑨容器形锁内 LeaseConflict→StartFailed（零写零容器，不误报 pending_verify）。

**Mac 票 8184409413（平台感知）**：
- **stat reader 单一事实源**：`device_contract.stat_start_time(pid, *, platform, runner)`——Linux /proc 字段 22（解析抽 `_parse_proc_stat` 纯函数）；darwin `ps -p <pid> -o lstart=`（**PID 形+显式列形+LC_ALL=C**（整体层 8185042524），本地墙钟→epoch 秒；畸形/非零 rc/OSError→None 不猜）；EngineManager 增 `stat_reader` 注入（缺省=契约函数），进程/容器 holder 采集两处同源；holder_verdict 既有 stat_reader 注入面对齐。**resolve/reconcile 双核同源接线登记为 R4c 强制项**（见下）。
- **darwin 设备声明门**：`spec_device_key(platform)`——darwin 上 uuid/index 声明→`device_selector_unsupported_on_darwin` 失败关闭（白名单/探测之前；engines 白名单消费面拒发射**不落 legacy**，零 spawn 零账负例在）。整体层 8185042524/F4 8185013518 认可：此门正确且**不缩减 P1 Mac 范围**——Mac 受管剩余门独立列清单（见 R4c/P1 登记）。
- **生命周期入口全核**：sleep 新增受管守卫（pending_reclaim 409——其唯一出口 wake=kill+重部署被 stop 阻断，入睡前阻断避免滞留）；wake 失败关闭负例（不重部署不杀进程租约保留）；idle reaper 命中受管→stop 阻断被吞记重试（进程不杀租约保留负例）；孤儿卸载收敛 failed/pending_reclaim（stub mgr 断言旧 stop 零调用）。
- **Mac 占用面策略（登记）**：macOS 无 nvidia-smi→缺省采集器 OSError→None→闸 unknown 拒发射（失败关闭）；darwin 受管入口已被声明门闭合，无 NVIDIA 合同宣称面。

**R4c/P1 整版强制清单（登记，双席 8185013518/8185042524）**：①resolve/reconcile holder 双核与回收核验**同源接线**（stat_reader 实接，非注释）；②Mac 统一内存域键+预算账本（峰值/系统保留/实际预算，首期至多一个重任务=M02）；③Mac holder 双核（ps lstart 同源 reader）在回收 verifier 内真接；④真实 Metal 证据（M01，验收窗口）；⑤allow_reclaim=True 字面调用静态断言；⑥lease 删除入 R4c 完整 verifier。不以 Linux selector 通过称 Mac 完成。

**测试面**：契约 49（+10：index 白名单 RED→GREEN、代词/非 canonical 负例矩阵、canonical 正例、darwin 声明门+legacy 不变、stat reader 平台感知 7 例含 LC_ALL=C 钉）；wiring 42（+19：目标卡过滤正反例/同 PID 多行/缺省采集器畸形行/现场窗三态/Popen OSError 撤销/darwin 拒发射/stat_reader 注入/adopt 守卫+交错/记录不可读/身份不符/reaper/sleep/wake/孤儿收敛/docker inspect 诊断+锁内冲突）；受影响八套件 246p+2sub exit=0。

- **Mac 平台范围票 8185168657 补强（推前小修）**：`stat_start_time` PID 形白名单先行（复用 holder 形：非 bool int ∈ [1, _PID_MAX]）——bool/非 int/越界一律 None 且**采集面零调用**（RED 实证：int(True)=1 会变 `ps -p 1` 探测 init；负例 8 形×双平台 + 边界 1/_PID_MAX 到达 runner 正例）。跨 reader 语义登记：darwin lstart=本地墙钟→epoch 秒、Linux=时钟 ticks→秒，**记录与核验同 reader 同源故可比较**（不跨 reader 对读）；resolve/reconcile 同源接线=R4c 强制（上文清单①）。契约 50 + wiring 42 exit=0；全量 **r19（最终树）** 见 `.superpowers/sdd/plan/pytest-full-r19.log`（r18 中途作废：树变更前停跑，其进度线中段一枚 F 不可归因——若 r19 复现将带明细归因）。

### R4b 点核轮二（整体层 8186073205 三处 + 自动安全扫描三项并入，单提交）

- **票①**：spec.device 键在即声明意图——present 非 dict/null/空 {} = malformed 拒发射（不落 legacy；仅「键不存在」=no_device_declaration）。
- **票②（F4 权威版分阶段身份）**：reserve 前仅内存分配 instance/gen（`_staged_instance_record` 不落盘）；**reserve 成功后、launcher 前**原子持久化（`_persist_instance_record`，进程/容器共用；OSError→LaunchNotStarted=可证 pre-spawn 撤销，无 entry 无对象不写半记录）；**spawn 后任何失败绝不删记录/清租约**（pending 留证；不用 unlink）。reserve 冲突→无记录+旧入口正常（死锁闭合）；持久化失败→撤销+无记录；Popen OSError→记录已在=证据保留（落盘点语义，孤儿记录归 R4c 孤儿处置面）；docker except 区 LaunchNotStarted 映射随持久化点复活为活分支。
- **票③（F4 裁决，覆盖安全扫描 F2 单值集诉求）**：现场 mine 逐行目标优先——同 PID 多行**含目标行即设备一致**（混合行不误拒），无目标行才 definite mismatch；目标他 PID 占用另查。
- **安全扫描三项**：F1 观测面统一形状门 `_normalized_occupancy`（注入面与缺省采集器同标准——非列表/非 dict 行/bool pid/空 uuid→None，无 uuid 行不得当「非目标卡」放行）；F2 被 F4 票③裁决覆盖（混合行不拒，回执声明分歧）；F3 `is_managed_object` entry 缺省自读账本（adopt/sleep/卸载收敛无 entry 调用面不因省参绕过 device_key 面；identity-mismatch 分支改显式无 device_key entry 触达）。
- 验证：契约 50+wiring 47（+5）exit=0；受影响八套件 246p+2sub exit=0；全量 r20 见 `.superpowers/sdd/plan/pytest-full-r20.log`。

- **F4 点核轮二补强（同提交）**：`is_managed_object` entry 语义三分——省参（`_ENTRY_UNSET` 哨兵）=自读账本；**entry=None=调用方已判定查无（不重读）**（避免重读掩盖「已判定无运行账」；stop/reconcile 显式传 None 面同）；显式 entry=按给定值判。持久化失败负例扩 PermissionError（OSError 子类同撤销面）+save 层原子 tmp 失败清理断言（目录零 `e4.json*` 残留）。同 PID 多 GPU 混合行行为单列回执（输入/行为/理由+独占边界开放点请整体层明确票）。
- 契约 50+wiring 49+守卫面五套件 178p exit=0；全量 r21（最终树）见 `.superpowers/sdd/plan/pytest-full-r21.log`（r20 因树变更中途停跑作废）。

- **Mac 并案票 8186288304（测试平台依赖）**：`EngineManager` 增 `platform` 注入 seam（判定逻辑不变——缺省 sys.platform，与 stat_reader/device_runner 同族）；wiring 夹具 `_make_mgr`/`_HealthyManager`/`_Unhealthy` 全部固定 platform="linux"，darwin 用例改 `platform="darwin"` 注入（移除 sys.platform patch）；契约 index 正向/映射/白名单矩阵显式 platform="linux"。自查：spec_device_key 仅契约文件调用且全钉；无真实 nvidia-smi 依赖；不 skip；darwin unsupported 与 pre-spawn 零 reserve/launcher/账负例保留。契约 50+wiring 49 exit=0；全量 r22（最终树）见 `.superpowers/sdd/plan/pytest-full-r22.log`（r21 因树变更中途停跑作废）。

### R4b 开放点裁决落地（整体层 8187195850 + F4 同题独立裁决收敛=判）

- `_onsite_evidence_check` mine **全行集校验**：任一行 uuid≠声明值 → RuntimeError `holder_on_undeclared_device`（阻断留证）——覆盖此前票③「目标行优先」。裁决理由入注：目标行存在不足为凭（同一进程在他卡闸面即占用者，两处身份判定不得矛盾；「驱动层不可能持他卡」是假设非证据；多设备需求另审不动；不以 env 单值/C 卡闸可见性作放行理由）。
- 测试：test_onsite_undeclared_device_row_blocks——目标+他卡两序混合均拒（断言 reason 令牌）+单目标行正例不变。RED 实证（前树混行放行→改后拒）。
- 契约+wiring+engine_manager 115p exit=0（r23 因补充票并案停跑作废）。

### R4b 补充票并案（整体层 8187298149 三项+nit④，F4 同头确认；与混行裁决同提交）

- **①post-spawn 提交面冲突分流**：`launch_txn.CommitConflict(LeaseConflict)` 新类——launcher 证据形状不足（pending_verify 在账）与 `host_leases.commit` 冲突均属 post-spawn（运行对象已创建）；进程/容器两形 `except CommitConflict → EngineOpError(pending_reclaim 409)`（保留对象+账面行），reserve/validator 面（pre-spawn）仍 LeaseConflict→StartFailed。负例：mock commit 冲突→两形均 pending_reclaim、对象/容器保留（rm 零调用）、账面行在。
- **②_reconcile_docker 顶部统一判定**：entry 预读+`is_managed_object(eid, entry)` 取代「实例文件存在」判定——device_key 在而记录缺失/记录损坏同 managed_deferred（零清账零收编）。
- **③日志面准备失败**：launcher 内 log_dir.mkdir/open 包 try→OSError（含权限失败）→LaunchNotStarted（Popen 前确定未创建，撤销预留不占 pending 资源）；legacy 发射路径（reserve 前）语义不动。负例：根只读 chmod 0o500 实权限失败→StartFailed 零 spawn 零账。
- **④nit**：deploy_wizard 注入 facts 而 host_profile 缺省时自 facts["profile"] 回退（生产 facts=None 路径不变；darwin 面预算 note 真触画像断言）。
- 契约+wiring 50+wizard 23+txn 32 exit=0（r24 因 Mac 并案停跑作废）。

### R4b Mac 同头票 8187415679 并案（四项）

- **①平台钉定补漏**：test_device_contract.py uuid 直声明（多行形）与 no_declaration/malformed-spec 两处机械补齐 platform="linux"——契约 13 个 spec_device_key 调用点全显式；全目录自查零残留（spec_device_key 仅契约文件；wiring 夹具已全钉；无真实 nvidia-smi/proc 依赖）。
- **②darwin 三例真实红（全链/onsite mismatch/ready-failure）根因处置**：共性=holder start_time 经真机 reader（缺省契约函数在 Mac 走真 ps 面）——夹具 `_make_mgr` 注入合成 stat_reader（1700000000.0+pid，平台无关化 holder 记账面，spawn 存活断言/路径不动、不 skip）；**不掩盖证明**=test_default_stat_reader_wiring_not_masked（缺省 wiring 经 device_contract.stat_start_time 落账，mock 断言 called+值落租约行）+契约层 darwin lstart 分派 runner 注入用例在；Mac 真机 ps 面随同头 d2d5973→新 SHA 复验（darwin 支发射本体 P1 Linux-only，engine 层 darwin 真发射不可达）。
- 全量 r25（最终树）见 `.superpowers/sdd/plan/pytest-full-r25.log`。

- **F4 裁定并入（8187854506）**：Mac 三红根因未证——合成 reader 夹具回退（猜测性修改不推），仅保留实证项：平台钉定（契约 13 调用点全显式 platform）、CommitConflict 分流、补充票三项+nit④、混行裁决。已请 Mac 提供三红完整 traceback/桩 argv/环境/存活观测/复跑命令（#256 comment-8187854506），证据到位后先根因定位再修，不用 skip。not-masked 用例重框为独立 wiring 属性（缺省 stat_reader=生产契约函数）。全量 r26（最终树）见 `.superpowers/sdd/plan/pytest-full-r26.log`（r25 含猜测性修改作废）。

### R4b 段收口（整体层段票通过 8188375512）

- **整体层通过**：覆盖 22455fb（独立八套件 283p）——混行裁决/CommitConflict 分流/log OSError→LaunchNotStarted/_reconcile_docker 统一判定/wizard 回退/平台钉定/静态两零（release_lease 0 提及、allow_reclaim=True 生产零字面）全核销；**同意进入 R4c 段**。
- Mac 三红（_capture_popen env 判据疑混入 lsof）按 F4 8188270170 待探针证据另轮，本席不作猜测裁决；test_launch_wiring 头注释旧文案随 Mac 根因轮清。
- R4c 送审要求（整体层预告）：完整回收 verifier+生产零 allow_reclaim 字面+旧入口归一+真机分端证据。
- **R4c 开工门待齐**：整体层 ✓；Mac 同头段票未给（Mac 压三红+探针）——待三红修复+Mac 同头复验+Mac 段票后开段，不提前。

### R4c 设计稿 v1（F4 授权设计阶段；实现等双席设计票+CI/Mac 同头门）

- 送审件：`docs/sdd/local-inference-phase-one/r4c-design.md`——分段 R4c-a（verifier 契约层）/R4c-b（旧入口归一接线）/R4c-c（Mac 统一内存域机制面）+真机证据另窗；与 Mac 三红取证分开提交/票。
- 同源 reader 贯穿：stat/occupancy/budget 三注入面 launch 记录与 resolve/reconcile 共用（resolve/reconcile 增显式 kwargs，缺省 None=verifier 降 unknown 保留——失败关闭）。
- 回收=holder exited(双核)∧resource clear(≥2 探针)∧identity match 三者同时成立；pending_verify/pending_reclaim 为运营可见阻断态非删除队列；旧 resolve exited 单证据删行替换为双证据（API 形不变语义收紧，CHANGELOG 登记）。
- 旧入口矩阵九格（stop/sleep/wake/uninstall worker/converge/reconcile 进程+docker/adopt/idle reaper）同一 verifier；adopt 恒拒候补请整体层确认；静态 allow_reclaim=True 生产零字面入 CI 门。
- Mac M02：统一内存域键+预算账本（峰值/系统保留/实际预算；域级互斥=单 lease 行自然互斥；预算未知拒发射）；darwin 声明形（domain 显式声明 vs 自动入域）与 darwin 现场证据最低充分集**请双席/Mac 票确认**。
- 断链残留处置：verifier 为唯一删行面；孤儿记录默认保留+orphan_record 可见不静默。

### R4b 补充票三项必修（整体层 8188515400 实机实证；R4c 开工前置）

- **①UUID canonicalize（实机实证方向修正：nvidia-smi 实出小写 hex）**：`canonicalize_device_uuid`（GPU- 前缀保留+hex 全小写）入 spec_device_key uuid/index 两分支——键/normalized/carrier 统一规范形；`_same_uuid` casefold 覆盖 gate/onsite 全行集/others/锁内 validator/容器 DeviceRequests 五面双向免疫；binding_verdict 载体比较 casefold（用户 env 大写同卡=bound 不误断链，他卡仍断）；`_device_decl_equal` legacy entry 同义大小写不误报 drift（负例=大写声明+小写实占同卡拒发射；正例=大写声明发射 env 载体 canonical 小写）。**键形迁移**：新 canonical 键；现无生产租约存量；旧混合键不自动回收条款留 R4c verifier（台账登记）。
- **③post-spawn 证据面窄化兜底**：onsite（mismatch/外部占用/窗尽）与 holder 不可读统一抛 `LaunchEvidenceUnknown`（docker 局部 _block 工厂同步改类，修遮蔽）；两形 except 链尾（LaunchNotStarted/CommitConflict/LeaseConflict 之后）→ pending_reclaim 409，`__cause__` 原始类型断言；任意裸 RuntimeError 不兜底（编程错误照常上抛）；reserve 面 StartFailed 不变。旧 RuntimeError 断言 9 处按票面迁移 EngineOpError/pending_reclaim。
- **②窗口收口=小设计票**（不改码）：launcher 一次性 commit 重排入 r4c-design.md §3.2——launcher 未返回前不持宿主锁等待 ready/CUDA；预留持续阻断；ready/证据失败同身份 pending_verify 留证；迟到 commit 不晋升（TTL+证据窗校验→CommitConflict 409）；迁移负例显式（旧就绪失败 pending_reclaim 用例迁 pre-commit pending_verify 面）；待双席小设计票批后随 R4c-a 落。
- **R4c 设计稿 v2**（F4 8188592136 五点增量并入）：§3.1 可恢复回收事务（先标记 CAS→收据+账面→物理删行；不可先删唯一租约）；adopt 恒拒零写零信号不隐式清孤儿；§3.3 进程 identity 补端口+配置指纹；§4 Mac 退出与预算释放独立对账（最低充分集待 Mac 票）；§5.1 裸 exited seam 不用于生产回收（liveness 注入仅测试面）。
- 验证：契约+wiring+engine_manager+device 143p+2sub exit=0；全量 r27 见 `.superpowers/sdd/plan/pytest-full-r27.log`。

### Mac 三红根因落地 + v2 对齐（Mac 8189232282 实证 / 8189293667 v1 方向同意）

- **三红根因（实机实证）**：夹具 `_capture_popen` 以 env 非 None 判引擎——macOS 上 ps/subprocess 探测也带 env 被误记 _spawned（非 lsof）。修：**按明确引擎 stub argv 捕获**（保留真实 Popen 身份，不宽泛过滤）；teardown 直接清本测登记 pid（SIGTERM，不经旧 stop 绕过生产保护，防孤儿泄漏）；夹具注入受控 stat_reader（platform=linux 面；darwin 真实 reader=契约层专项+Mac 同头复验，避免伪平台/真 reader 混合）；头注释旧文案回滚更新（⑥语义迁移/⑤异常分流/⑨夹具注记）。
- **v2 设计稿对齐五项（逐项入 §3.1/§4）**：先验归属再信号（归属未证不发破坏性动作）；stop 不删声明（声明摘除属 uninstall/reconcile 面）；CAS 后最后解阻断（删行/解阻断为最后一步）；多次同信号不算独立证据（「≥2 独立探针」之独立=异源）；净 budget 不重复扣 reserved。
- **两个提交**：①R4b UUID/异常+Mac 夹具（代码）；②R4c v2 设计（docs）。分别回执。不开生产回收。

### R4b 段收口（整体层 8189936780 并案票）+ R4c v2.1

- **①③核销，R4b 段收口**（整体层实机探针复核：大写声明+小写占用行→拒；八套件 290p）。
- **v2 有保留同意→v2.1**：预算口径统一为**净口径全链只扣一次**——budget_bytes=可用推理预算（已扣 reserved），闸=`requested+同域已有占用+在途承诺 ≤ budget_bytes`；毛→净换算仅在 budget_reader 内部一次；§3.1 补恢复两态定形（标记+收据=裁决已落只幂等删行不重跑 verifier；仅标记=裁决未落回滚保留阻断）。
- 开工门（整体层 8189936780）：预算口径统一 ✓（本提交）+双席点核+CI/Mac 同头。

### 追加票两小修 + v2.1 定稿增补（整体层 8189978360/8190058714）

- **①docker inspect 嵌套证据形状先校验**：State/Config/HostConfig/NetworkSettings 非 dict 与 DeviceRequests 条目非 dict → _block（inspect 嵌套形状畸形——pending_reclaim 409），.get 链 AttributeError 不再逃逸兜底（RED：四字段+条目矩阵）。
- **②CUDA env 冲突判定 _same_uuid 同源**：用户 env 大写同卡≠冲突（canonical 载体覆盖发射），异卡仍拒（RED 实证：大写同卡误拒→修后通过）。
- **v2.1 定稿增补（§3.1）**：reclaiming 置位前双前置（identity 双核先验+信号前状态持久化 action/attempt+资源观测同原子写）；恢复不得仅凭收据假定 stop/rm 已发/对象已退——先核退出+资源可用两独立证据再账面完成，任一 unknown 撤销标记保留阻断（原 lease 不删）；信号只随首次裁决，恢复不重复不补发信号。
- 验证：九套件受影响面全绿（r29 全量见 pytest-full-r29.log）；两提交分推（docs 定稿 / 代码两修）。

- **Mac 定稿票 8190175564 四项并入**：①§3.1 净 budget 式与 §4 同式（requested+observed occupancy+uncounted commitments≤net budget，承诺不重复计）；②§2 状态图/R4c-b 表三态（正常 stop 完成保留身份记录/恢复 CAS 阻断/显式孤儿处置；无 lease 无 entry 有记录不自动当 orphan——须先核无同代 CAS）；③§3.1 恢复语义重写（每次恢复重核同代身份+实际退出+资源可用+同代 CAS；action/attempt 三态=未发/结果不明/已核退场，不凭收据推断；无收据可撤位或保留阻断但绝不删除/重发许可）+§6 补三类恢复负例+CAS 冲突/新代负例；④DeviceIDs 形状守卫（本身 list+各项非空 str，迭代前 _block；State.Pid 形状由 _valid_holder 门）。
- **Mac 8190080656 原三红/reader/异常已核销**；§3.2 证据窗独立小票未签不纳入已修。

### 终段票（整体层 8191110563）：R4b 全部收口 + R4c v2.1 设计定稿通过

- 覆盖 46abfed（代码 4bc119a、mainline exit=0，四套件 177p）：R4b 两小修核销；v2.1 恢复语义完整定稿（每次恢复重核四件/action-attempt 三态/不凭收据推断/置位前双前置/净 budget 全篇同式）。
- **R4c-a 开工门剩余**：§3.2 证据窗独立小票（双席签）+ CI/Mac 同头（Mac 三红复验+Mac v2.1 完整票）。
- R4c-b 排版小疵随点核修不扩范围；P2 不开。

### §3.2 证据窗独立小设计票签核（整体层 8191181818）

- 六条全同意：**三时域独立**——单调 deadline（≤ready_timeout 证据等待窗）≠账本 TTL 300s（预留寿命）≠锁退避 10s，deadline 不能替代 TTL；对象未就绪不得写 lease 或可路由；进程提前退出立即留证不空等。
- **切片顺序裁决：§3.2 一次性 commit 重排为 R4c-a 前置**（先重排 commit 时序再写 verifier，避免 lease 状态机二次返工）→ R4c-a → R4c-b。
- 本切片不含生产回收行为；回收开工仍以双席设计票+CI/Mac 同头为门。

### Mac 双票 8191254203+8191445106 两修（§3.2 小设计双席签核）

- **①inspect 形状守卫加强**：根 JSON 必须 dict（clear+非对象负例）/NetworkSettings.Ports 必须 dict/目标 port 绑定必须 list 且逐项 dict+HostPort 非空数字串；缺/空=已定义失败关闭；六负例矩阵均 _block→pending_reclaim 409，不 AttributeError/TypeError、不泛异常兜底（RED 实证 :1114）。
- **②§5 孤儿归类收紧**：无 lease 无 entry 有记录**不自动当 orphan**——三桶归类（同代完成记录=合法终态/同代恢复中=reclaiming 在不触碰/未核实且不在前两者=显式 orphan 默认保留）；§3 步骤 4 三态与 §5 同源同词汇。
- **§3.2 Mac 补强四点**（共享单调 deadline 不在 ready 重置/持锁后双查 deadline+TTL 且 now==expires 拒/ready 同代终检后 commit 才发布可路由 entry+health/恰到期与 B 接管屏障负例）——纳入后续切片 RED→GREEN。
- 验证：wiring+engine_manager 77p exit=0；全量 r31 见 pytest-full-r31.log。

- **r31 一败点名归因（test-only 稳定化，随段）**：`test_metrics_api.py::DailySeriesEndpointTest::test_rows_bucket_by_local_day_and_gaps_filled`——「4 天前 30 分」戳距 days=5 窗最旧日边界仅 30 分钟，**每日 00:00–00:30 本地时运行即落窗外**（r30 00:30:xx 恰边界内过/r31 00:4x 落窗外败，非 R4b diff 面）；修=戳移 3.5 天前窗内中部（test-only 不触生产）。metrics 面 59p+16sub exit=0。

### 开工前小修点核票通过（整体层 8192656366）

- 覆盖 050b025（代码 7f1b2a2、mainline exit=0，五套件 236p+16sub）：①inspect 六负例在案②§3/§5 三桶统一③metrics 稳定化生产未动。
- **门=本头双票+CI 绿，齐后先开 §3.2 切片**（顺序已签核：§3.2→R4c-a→R4c-b，不含生产回收）。整体层 ✓+CI ✓（mainline）——**待 Mac 同头**（v2.1 完整票/§3.2 Mac 小票/三红复验）。Mac 三红另轮；P2 暂停不变。

### §3.2 一次性 commit 切片（CI 四绿+Mac 同头门齐开工；8191181818/8191445106/8191254203）

- **重排**：launcher 锁外承担 spawn→holder 双核→onsite 有界证据（封顶共享 deadline）→ready 门→**同代终检**（进程=port_owner 归本 pid；容器=inspect 二检同 id/标签/端口/设备）→重取锁 commit（TTL 面由 commit 定形）；launcher 内迟到查（`self._monotonic() >= deadline` 恰到期拒→LaunchEvidenceUnknown）。**entry/health 只在 commit 成功后发布可路由**（对象未就绪不写 lease 或可路由）。
- **三时域独立**：证据/就绪共享单调 deadline（`self._monotonic` 注入 seam；不在 ready 重置）≠账本 TTL 300s≠锁退避；docker inspect 全字段核提取 `_inspect_verify()`——run 后首检+ready 后二检。
- **迁移负例六组**：进程/docker 就绪失败迁 pre-commit pending_verify（无 lease 无 entry 不可路由，对象/容器保留）；迟到 commit 不晋升（slow probe 越窗）；恰到期（>=拒）；等待期提前退出立即留证（不空等满窗）；B 接管屏障（port_owner 终检）；未就绪不路由（嵌入迁移面）。
- **实现注记**：docker launcher 的 `pid` 改由 `_inspect_verify()` 返回 holder 取回（局部作用域迁移）；早退负例在实现前已 emergent 绿（stub 即退与 holder 读竞速——pre-commit 留证路径同形），重排后语义钉死。
- 验证：wiring 63p（六组负例+迁移全绿）+受影响九套件 306p+18sub exit=0；全量 r33 见 pytest-full-r33.log。

### §3.2 实现票两必修+安全扫描三项（整体层 8194029034 + F4 + 自动安全扫描）

- **①锁内晋升前重核（必修）**：`host_leases.commit` 增可选 `commit_validator`——**持锁内、身份核验后、晋升前**执行（launch_txn.launch 经 `commit_validator_factory(ctx)` 透传，engines 闭包持 deadline）；拒绝/异常=同身份转 pending_verify 留 holder（TTL 迟到同族路径）→CommitConflict→409；无 validator legacy 形不变。launcher 外提前查**撤除**（不能代替锁内重核）。屏障负例=计数时钟（launcher 面窗内通过、commit validator 面越窗→零接管）。
- **③commit 后发布面失败分类（必修）**：entry 写失败→pending_reclaim 409「lease 已提交但 entry 发布失败——不可路由」（不清 lease/不杀对象）；health/note 失败→409「不宣称路由健康」。负例进程形两例（docker 同构面）。
- **②裁定**：ready 后外部占用漂移归 R4c-a verifier/reconcile——本切片 docker 二检同代一致（pid/start_time 更替拒=安全扫描②）已足，不加 onsite 二核。
- **安全扫描②**：docker 首检 holder 不可变——二检 pid/start_time 任一变更（容器重启换进程）=LaunchEvidenceUnknown「容器进程已更替」（负例=二检 pid+1 注入）。
- **nit**：_wait_ready sleep=min(0.2, remaining) 防过冲。
- **实现注记**：docker/进程两形 launcher 的 deadline 双写（闭包 ctx=尾段通道+_ctx=事务 ctx validator 用）；测试迁移一次 regex 截断事故（嵌套 def 匹配）已重建。
- 验证：受影响十套件 370p+18sub exit=0；全量 r34 见 pytest-full-r34.log。

### §3.2 Mac 票四项+双席收敛（8194160325/8194631122）

- **①onsite deadline 窗模式重做**：deadline 模式=共享单调窗唯一上限（**不与 attempts 次数截断混用**——1.2s 证据 2s 窗内不 0.8s 误拒）；每轮 remaining 检查、探测 timeout（_probe_occupancy 增 timeout_s，缺省 5 不变）与 sleep 按剩余钳；attempts/poll seam 保留（legacy 次数窗）；受控单调时钟注入正例（0.7s 出现过）+合计超时负例（采样 >5 证明不截断）。
- **②提交前窗内终检刷新**（整体层 8194631122① 分界：提交前窗内刷新属本切片/提交后长期漂移归 R4c-a）：进程=holder 双核一致+port_owner 同一+**现场占用重采样**（外部同卡变更/观测丢失拒）；docker=holder 不可变（更替拒）+二检后 onsite 刷新。负例=ready 后外部占用漂移拒+观测丢失拒。
- **③容器确证退场立即留证**：_wait_ready 增 exit_check 回调（进程=proc.poll；docker=有界 inspect 节流 ≈1s 一次，缺失/未知失败关闭交窗尽）； onsite 窗内同接 exit_check（进程提前退出立即留证不空等）。负例=容器秒退 elapsed<8s（窗 10s）。
- **④健康发布原子性**（health 失败无 healthy 残留）：三态——探测失败=entry 不发布不宣称健康；写失败=409 不清 lease/不杀对象；note 失败=**entry/health 一并标 pending_reclaim（health=unknown）**+409，lease/对象/实例记录保留 R4c 恢复。负例=note 失败后 entry.health!=healthy+pending_reclaim 标志在。
- **迟到 commit 复合面**：slow probe 越窗 → 终检刷新窗尽或锁内 commit_validator 兜底——两脸皆「不晋升+留证」（断言复合）。
- 验证：wiring 68p+受影响九套件 306p+18sub exit=0；全量 r35 见 pytest-full-r35.log。

### §3.2 追加票八项+Mac 同头票两项（8195600399①-⑤/补充票②A·B + Mac 8195660402①·②）

- **①pre-spawn 非 OSError→LNS（追加①）**：两形 launcher 确定未创建段（persist/argv/env/断链/日志面）任何异常（含非 OSError 参数形状畸形）统一 `LaunchNotStarted` 撤销——不泛化 post-spawn；Popen 同步失败面扩同语义（抛错即未创建）。负例=resolve_launch_argv TypeError→StartFailed+零 spawn+零账本行。
- **②holder 即存+随行持久化（追加②）**：两形 launcher holder 算出即存事务 ctx（`_ctx["holder"]`/device_value/container_name/pid 同步入 ctx）；`launch_txn._mark_pending` 增 `holder` 参——转 pending_verify 时白名单持久化（无效/缺失不写行内既有值保留）。负例=证据失败后行内 holder 白名单可核。
- **③commit 写账面同族分流（追加③/B）**：`launch_txn.launch` commit 调用处捕 `OwnershipBusy`（决策锁忙 10s）+`OSError`（写盘）→尽力 `_mark_pending` 留 holder（失败留痕不改原行）→`CommitConflict` 保原异常链→engines 面 pending_reclaim 409。负例两例=第 2 次 _save_leases 炸/第 2 次取锁炸（reserve 放行 commit 段炸）。
- **⑤实例记录必填校验（追加⑤）**：`load_instance_record` 增必填门——instance_id 非空 str、generation 正 int 非 bool、config_fingerprint 非空 str、created_at/updated_at 数值非 bool ≥0；违例=InstanceRecordUnusable 原件字节不变（16 组负例循环）。
- **②A 锁内有界单样本终检重核（补充②A）**：engines `_commit_gate(c)`——commit_validator 闭包扩展（deadline ∧ gate）；进程形=proc 存活+双核一致+port_owner 归属；docker 形=inspect Running 明确 true+双核；共用=现场单样本（mine 行集全在声明卡+目标卡无他 PID；他卡行不阻断——与 onsite 判定同构）；探测异常一律失败关闭。负例=commit 入口翻转外部同卡 PID→不晋升 pending_verify+entry 不发布。
- **F4 钉①**：request_begin 数据面准入（候选/待回收 fail-closed 不吸流）已在树，负例补落（note 失败后 request_begin=None）。
- **Mac 8195660402① 准入同源三面**：engines `admission_ready(eid, spec)` 统一口径=「已 commit（entry 在场）+完整发布（health=="real"∧¬pending_reclaim）+同代（entry.generation==账本行 generation）」；非受管恒 True；账本不可读/跨代 fail-closed。接线三面=pools_http `_engine_ready`（直路由/裸名 tier1，CloudHandlersMixin 共享单点）+`EngineHealthMonitor.probe_once`（owned 后、探测前——未发布不探不记 healthy，快照面随 note 闭合池门）+request_begin（已在树）。负例=候选形 admission_ready False+probe_once 探到 healthy 仍记 unhealthy+build_runtime_view 不收。
- **Mac 8195660402② 有界确证退场**：`_container_gone` 判据修=`stdout=="false"` 才确证（rc0 空 stdout=unknown 失败关闭，负例=空 stdout 等就绪门自然窗尽）；定义提前至首轮 onsite 前，**两形 onsite（首轮+二检后）传 exit_check**——容器退场立即留证不耗满窗（负例=elapsed<1.5s）；`_wait_ready` probe 前窗尽立即退出（exit_check 慢查询拖过 deadline 不得发负预算探测，负例=首轮 exit_check 拖越 0.04s 窗零负预算调用）。
- **实现注记**：事务 ctx 与尾段闭包 ctx 双 dict——gate 读 `_ctx["proc"/"pid"]`（launcher 末段补写）；gate 判定形别=proc 在=进程形/container_name 在=docker 形/皆无=未知形失败关闭。
- 验证：wiring 81p+launch_txn 31p+十套件 308p+2sub exit=0；全量 r36 见 pytest-full-r36.log。

### 2653ac5 点核修复轮（Mac 8195660402 续+整体层 8196961084/8196990743 + 安全扫描三项）

- **admission_ready 值域修正（不放行主因）**：判据 `health=="real"` 系不存在字符串（probe_health 值域=healthy/starting/unreachable）——修为与 probe_health 值域同源 `=="healthy"`；并按安全扫描②加强身份证据核：row `state=="lease"` ∧ instance_id ∧ generation ∧ root 全符（跨根/接管 fail-closed）；签名删 spec 参（实未用）。真实成功正例（不 mock probe 健康词）=start 后 entry.health=="healthy"+admission_ready True+request_begin 准入+probe_once 记 healthy+build_runtime_view 收 stub-model；负例=starting 同拒/账本行转 pending_verify 拒/root/instance_id/generation 逐项篡改拒。
- **request_begin 四面同源**：原仅查 pending/unknown——改为直接调 `admission_ready`（直路由/池/采集拍/request_begin 四面一口）。
- **inspect 有界+共享完整同代核（小注 A/B）**：模块级 `_inspect_payload_verify`（Id/Running/Pid/实例代标签/DeviceRequests 唯一对应/HostPort 全量，ValueError 带诊断）——`_inspect_verify` 首/二检 fetch 增 `timeout=min(10, remaining)`（不落默认 10s 拖穿共享窗）+复用共享核；`_commit_gate` docker 分支换共享核（完整证据+holder 双核）——终检后同名替换/标签/绑定变化不晋升（屏障负例=label_mismatch/id_mismatch/hostport_mismatch commit 入口翻转三连）。
- **gate 反扩窗修正（小注 A）**：`max(0.1, remaining)` 删——remaining<=0 即拒；probe 前重算 remaining；末尾 deadline 复查（恰到期/超窗不晋升）。负例=剩余 0.05s 时 probe 预算 spy 断言 ≤0.05（原实现 0.1 反扩被捕获）。
- 安全扫描③ commit 面复核：host_leases.commit 持锁内采样 clock+晋升前 TTL 重查已在树（299s 请求/301s 获锁按过期处置），本轮补 gate 面闭合。
- 验证：wiring 87p+launch_txn 31p+s7 17p+十套件 314p+2sub exit=0；全量 r37 见 pytest-full-r37.log。

### f3887fa 点核修复轮（整体层补充票③ 8197775877 + Mac 8197805886 并案单提交）

- **①TTL 晋升前最后一跳（补充票③①）**：host_leases.commit 原 TTL→validator→晋升——validator 自身耗时（docker inspect 等）可越 expires_at 仍晋升；修=validator 通过后重采 clock()，走同一过期/pending 路径复核（pending_reason=late_commit_after_ttl）。负例=clock 侧效 validator 耗时跨 TTL（1000→1100 vs expires_at=1050）→ pending_verify 非 lease。
- **②gpu_present 布尔一致（补充票③②）**：host_facts 原 gpu_present=state=="ok"∧gpus 在分类前计算——holders 失败 profile degraded 时 gpu_signal=present 而 gpu_present=False（「有卡=无卡」）；修=返回 gpu_present 由最终 gpu_signal=="present" 派生。负例=holders 失败+概览 present 双值断言。
- **③锁内 docker gate pid 双值一致（Mac ②/整体层小注①）**：gate 原 inspect 新 pid 只比 stat_reader(start_time) 不比 holder.pid——同 tick 异 PID（start_time 同值）可晋升且 entry 用旧 PID；修=pid≠holder.pid 或 start_time 不符任一即拒。负例=commit 入口翻转 state_pid+常量 stat_reader（start_time 同值）→ pending_verify。
- **④回调后预算重算（Mac ③/整体层小注②）**：_onsite_evidence_check exit_check 后重算 remaining、<=0 即拒（零下一探针，不沿用旧 remaining 发占用探测）；_wait_ready 检查/实参同一正值采样（两次采样间跨线负 budget 不发）。负例=exit_check 占满 0.06s 窗后 occ_calls 空/probes 全正。
- **⑤池快照准入同源（Mac ④/整体层小注③）**：pools_http._engine_runtime_states 快照组装处加 admission 同步——owned ∧ ¬admission_ready → health=None（候选/预览即时 not-ready，不等下一采集拍；发前闸与展示同源）。负例=账本行转 pending_verify（下一拍未到）时池快照 health=None。
- _wait_ready 负预算面经上轮 probe 前窗尽 break 已闭合——本轮测试留作回归保护（绿灯）。
- 验证：wiring 93p+launch_txn 32p+host_facts 12p+十套件 319p+2sub exit=0；全量 r38 见 pytest-full-r38.log。

### a6c3d75 补充小注③（整体层 8198579476 + F4 同票确认）

- **packs 孤儿卸载收敛受管守卫前置**：converge_orphan_uninstalls 原 `is_managed_object` 仅在 `es is not None` 分支内调用——es=None（声明被外部移除）但实例记录/租约在的受管对象落 removed（进程/租约仍在），绕过 R4b 停止条件票统一 pending_reclaim；修=判定前置到 es 分支之前，受管对象无论声明在否一律 failed/pending_reclaim 保留（声明/账本/租约/实例记录原件）。负例=es=None+实例记录在→converged to failed+status=failed+error=PENDING_RECLAIM_CODE+记录保留。
- 验证：block5 25p+wiring 93p+launch_txn 32p+engine_manager+packs 203p exit=0；全量 r39 见 pytest-full-r39.log。

### §3.2 段收口（整体层 8199135330 通过 + CI 全绿）

- **整体层段收口票通过**（覆盖 eee54b629449372cbdccb25e26c015137d9ffc36，独立五套件 236p）：一次性 commit 切片全项核销——commit 时序/三时域独立（TTL 晋升前最后一跳探针实证）/提交前证据新鲜（commit_validator+锁内 gate）/失败四类分流/发布面分态（两阶段无 healthy 残留）/UUID canonicalize 五面/gpu_present 派生/admission 值域同源/池快照准入同源/形状门与反扩修。
- **当前头 CI 全绿**（PR #256 @ eee54b6）：af-mainline ✓ / impl-line-gate ✓ / product-e2e ✓ 1m29s / test-build ✓ 13m7s。
- **F4 确认**：保持当前头不开 R4c-a——待 Mac 同头补项票+CI 绿齐后由 F4 按既定门开放 R4c-a 设计实施。R4c-a 开工门=双席设计票+CI/Mac 同头（非生产回收开工，非整版放行）。

### R4c-a 回收 verifier 完整化（开工；F4 8199194382+整体层 8199135330 双票+CI/Mac 同头门齐）

- **范围**（r4c-design.md §0/1/2/5.1/6，F4 令严格）：device_contract.reclaim_verdict 完整双独立证据+identity 定形（三参 kwargs 形替换 R4a 放宽两参形）；resolve_pending/reconcile_pending 行为收紧（API/返回形兼容，kwargs 增量可选 stat_reader/occupancy_prober/resource_probes——缺 reader=unknown 保留失败关闭）；回收仅 holder.exited∧resource.clear∧identity.match，任一 unknown 零写，reasons 可见，resource False 优先 unknown，≥2 独立探针。**零旧入口接线、零新增生产删除原语、无 allow_reclaim=True 生产字面**；R4c-b/c、stop/uninstall/adopt、生产回收、真机均不开。
- **负例矩阵**：旧 exited 单证据删行不再回收（RED 迁移）/资源 unknown 保留/identity 跨代零写零信号/liveness=exited 但其他不齐仍不回收（§5.1）/单探针 unknown。
- ETA：~75min（RED+实现 ~40、全量 r40 ~15、回执 ~10）；约半程巡检。

- **实现**（RED→GREEN，10+3 RED 先行）：
  - `device_contract.reclaim_verdict(*, holder, resource, identity)` 三参 kwargs 完整形替换 R4a 放宽两参形——三独立证据同时成立才 reclaimable，reasons 逐项（holder=alive/unknown/invalid、resource_occupancy/available、identity），resource 确定 False 先于 unknown；`reclaim_identity_verdict(expected, observed)` 键集一致+逐值相等→match（B 零写）；`default_reclaim_guard` R4b 过渡闸形不变（旧合成内联，不再引用新形）。
  - `resolve_pending`/`reconcile_pending` 行为收紧（签名/返回形兼容，kwargs 增量可选 stat_reader/exists/occupancy_prober/resource_probes）：liveness=exited 不再单证据删行——完整 verifier（holder_verdict 双核 ∧ external_occupancy clear ∧ resource_available ≥2 探针 ∧ identity 行内自洽核）通过才删行；缺任一 reader/探针=unknown 保留（reason="reclaim_verifier_not_satisfied"+reasons）。
- **负例矩阵落定**：旧 exited 单证据删行不再回收（resolve/reconcile 三例 RED 迁移）/资源单探针 unknown 保留/liveness=exited 但 holder 双核不齐（stat_reader 不一致→PID 复用）仍不回收/跨代零写零信号（既有 293 面保留）/identity helper 键缺异→unknown。
- **正例**：三证据齐（exists=False+stat_reader 一致+occupancy []+双探针）→ reclaimed 删行可再预留（回收不改新代）。
- 验证：device_contract 54p+launch_txn 39p+十套件 335p+2sub exit=0；全量 r40 见 pytest-full-r40.log。

### R4c-a 点核修复轮（整体层 8200220493 四项 + F4 同票合流）

- **①资源异源结构化**：resource_available_verdict 换 `[{"source": 唯一非空 str, "free": bool|None}, ...]` 列表形——缺 source/空 source/**source 重复（同源改键名不得通过——判异依据是 source 非键名）**/free 非 bool 非 None（读取失败）/非 dict 项/非列表/单源→unknown；确定 False 先于 unknown。旧任意布尔键 dict 形不再构成证据（RED 迁移）。
- **②identity 独立现核+白名单**：resolve/reconcile 增可选 kwargs `observed_identity`（缺省 None=unknown——账面自证不构成回收证据）与 `expected_fingerprint`（账面行无 fingerprint，kwargs 增量补）；`reclaim_identity_verdict` 白名单定形——键集**恰为**进程五键（instance_id/generation/device_key/port/config_fingerprint）或容器五键（container_id/instance_id/generation/port/device_id）之一，逐键形状门（非空/类型/域：generation 正 int、port 1-65535、fingerprint 16hex、container_id 64hex）+类型严格相等（1 vs 1.0/bool 拒）；unrelated 相同键/全 None/缺键/未知键/跨形键集→unknown。
- **③reader 边界统一 unknown**：`_safe_occupancy_pids`（prober 异常/非 list/项非 dict/非法 pid→None）/`_safe_holder_verdict`（reader/exists 异常→unknown）/`_safe_resource_available`——异常不当 clear 不逃逸，原行零写+reasons 可见；resolve/reconcile 各负例（[None]/非 list/非法 pid/OSError/RuntimeError 五形态）。
- **④alive 晋升双核**：resolve alive 分支同走 holder_verdict 双核（缺 reader/PID 复用 start_time 不符→unknown 保留 pending，reason="holder_doublecore_not_alive"）；reconcile alive/busy 面同源（双核一致才 busy，不齐→unknown 非 busy）；「有效记录 start_time+现不存在=exited」已签形不变。
- 验证：device_contract 55p+launch_txn 47p+十套件 345p+2sub exit=0；全量 r41 见 pytest-full-r41.log。

### R4c-a 补项：holder 绑定待回收行（Mac 8200193721，整体层并入同头矩阵）

- **holder 绑定检查**：resolve/reconcile evidence 解出后——显式 holder 与有效行内 holder 的 PID/start_time **任一冲突→unknown 零写零信号**（reason="holder_not_bound_to_row"），不得借无关已退出对象删行内仍存活旧 holder 的行；退出确认与身份记录分开；不要求退出后读取实时 start_time（已签形不变）。行内 holder 缺失/畸形→不比对（verifier unknown 兜底）。
- **负例组合**：显式 PID 冲突/start_time 冲突/reconcile 同面→零写+行内 holder 未动；组合正例=显式=行内+资源齐+identity 现核→reclaimed（绑定成立不误伤）。
- r41 全量 1 failed 归因：test_packs_http T7a HTTP e2e 面断言——与十套件**并发执行**端口竞争（单独复跑 passed），非产品回归（本段 diff 生产零调用点）；r42 单独跑核。
- 验证：launch_txn 51p+device_contract 55p+十套件 349p+2sub exit=0；全量 r42 见 pytest-full-r42.log。

### R4c-a 复核修复轮（整体层 8201321800 四项残留 + F4 同票合流）

- **①alive 面核现场归属/外部占用**：resolve alive 晋升+reconcile busy 面同源——holder 双核后核 occupancy（自身 PID 之外的 compute 行=外部占用拒；观测缺/None/空行集=现场证据不齐 unknown；无 reader=unknown——不要求 resource.free，不是回收）；现场 identity 同核（observed_identity 白名单）。用例=自身占用可晋升/外部占用拒/缺现场 unknown 两入口。
- **②row_holder 缺失/畸形→unknown 零写**：显式证据不得单独替代账面身份（两入口齐资源/identity 也不得 reclaimed，reason="row_holder_missing_or_malformed"）；绑定检查限定写路径（reconcile busy/unknown 读面零写不拦，reserved 原语义保留）；正例统一有效行内 holder（显式省略或一致），无行内 holder 正例删除。
- **③source 归一判重**：strip+casefold 归一后判重/存储——"same" 与 " same " 不得两源；注册名固定映射归 R4c-b。
- **④False 完整采集优先**：遍 1 完整扫确定 free=False→occupied（短路先于一切形状归并）；遍 2 才归并 source/shape unknown——False 前/后×重复 source×free=None 交叉顺序负例（occupied 恒定）。
- 排版小疵：test_reconcile_alive_external_occupancy_unknown 落在 PendingResolutionTest 类内（归属随点核修）。
- 验证：launch_txn 55p+device_contract 57p exit=0；全量 r43 见 pytest-full-r43.log。

### R4c-a 第三头修复轮（F4 8201542924 + 整体层 8201986072 同轮合并）

- **reconcile alive identity 同核**（F4 静态实锤+整体层第三头①）：reconcile alive/busy 面补 expected/observed identity 核（与 resolve alive 同面）——缺失/不符→unknown 非 busy（reason="live_identity_not_matched"）；两入口负例（missing/mismatch resolve+reconcile）。
- **单探针 False occupied**（整体层第三头②/Mac③）：resource_available_verdict 确定 False 完整采集移到数量门之前——单探针 free=False→occupied，数量门仅用于 available。
- **原行 resource_key 绑定**（Mac 8201542924①+整体层收紧）：resolve/reconcile 持锁读取后核 rec.resource_key 与查找键一致——缺失/畸形/不符均 unknown 零写（齐套证据也不得晋升/删行）；identity expected 的 device_key 改用 rec.get("resource_key") 原行值（不得以查找键代替原行身份）；两入口负例（原账字节不变断言）。
- **测试 hash%1000 全消**（Mac②+整体层）：enumerate 唯一临时根替代 hash 派生目录名（Mac 复跑碰撞实证）。
- 排版小疵（随点核修）：test_reconcile_alive_external_occupancy_unknown/test_resolve_row_key_mismatch 落 PendingResolutionTest 类内。
- 验证：launch_txn 59p+device_contract 58p+host_leases 34p exit=0；全量 r44 见 pytest-full-r44.log。

### R4c-a 第四头点核（整体层 8202481403 通过，仅本段）

- **整体层点核通过**（78442daabb4519b44e540df75c72e43b43cb0179，直接 241p）：两处定形（reconcile alive identity 同核/单探针 False 先于数量归并）+Mac resource_key 绑定/hash 全消均独立核销，正例未误伤；技能轮无新增本段缺陷；扩大回归由整体层补同票。
- **待 Mac 同段点核**；R4c-b/c 不自动开工（维持门控）。

### R4c-a 第四头补项：UUID 卡归属核+reader 到达实证（Mac 8201542924①② 收严 + 整体层补充票 8202539842 撤回重核）

- **alive 占用核保留并校验目标资源 UUID**：`_safe_occupancy_rows`（保留 {pid, uuid} 行，uuid 非空 str 形状门）替代 pids 面——resolve alive/reconcile busy 面核 holder 实际占用**声明卡**（resource_key 的 `gpu:<uuid>` 目标，`_same_uuid` 同口径）且无他卡/外部 compute 行；target 不可解析/holder 不在 compute 面/错卡/外部 PID 均 unknown。负例=两入口同 PID 错卡（卡 B vs 声明卡 A）；正例=同卡晋升/busy。
- **reader 异常用例去假绿**：resolve/reconcile prober 异常/畸形用例改合法行内 holder 夹具+计数 spy 断言实际到达 reader（calls==1）+断言 unknown reasons 含 occupancy 不可观测+原账不变——此前无 row_holder 夹具被强 holder 门先拦（prober 调用 0，Mac 独立复现实证）。
- **alive 正例全迁 gpu: 键形**（声明卡归属核新语义——非 gpu: 键 target 不可解析保守 unknown）：promotes/own_occupancy/expired_busy/doublecore_busy/full_verifier×2/matching_row/card_binding 统一 `_KEY/_UUID` 类常量。
- 整体层撤回 78442 通过（补充票 8202539842）——本头覆盖其两项复现。
- 验证：launch_txn 61p+device_contract 58p+十套件 362p+2sub exit=0；全量 r45 见 pytest-full-r45.log。

### R4c-a 复核残留：reconcile alive 混合卡+reason 断言（F4 486e3e1 静态核对）

- **reconcile alive mine 全行集同构**：与 resolve 同构——holder **所有行** UUID 均属声明卡（混合目标卡+他卡行拒）+无外部 compute 行+缺现场证据 → unknown 非 busy。负例=两入口同 PID 混合卡（GPU-A+GPU-B 行并存）零写。
- **reader 用例原因断言**：reconcile prober 异常用例补 `reason=="reclaim_verifier_not_satisfied"`+reasons 含 occupancy 不可观测（防前置门伪绿；断言在树即过=真到达）。
- 验证：launch_txn 62p+device_contract 58p exit=0；十套件+全量 r46 见 pytest-full-r46.log。

### R4c-a 第五头：共享 alive 占用全量核+UUID canonical 校验（整体层 8203178145 + Mac 8203271649 合流）

- **共享 alive occupancy 全量核**：`_alive_occupancy_verdict(prober, holder_pid, resource_key)` 单点——两入口（resolve alive/reconcile busy）同构：holder **所有行** UUID 均属声明卡（混合目标卡+他卡行拒）+无外部 compute 行+观测可读；reconcile 混行 A+B/B+A 负例两入口。
- **UUID canonical 校验**：`is_valid_device_uuid` 先行——目标（resource_key 的 gpu:<uuid>）与观测行 uuid 均须 canonical 合法（`gpu:not-a-uuid`+同文观测两入口负例；`_safe_occupancy_rows` 观测行 uuid 非法→None→unknown）——_same_uuid 同文比较不构成合法设备证据。
- **reader 夹具键统一**（Mac 8203271649 测试有效性）：reconcile prober 异常用例账键/observed 键统一合法 GPU 键——identity 不再保底短路，reason="reclaim_verifier_not_satisfied"+reasons 含 occupancy 不可观测断言有效。
- 验证：launch_txn 63p+device_contract 58p+十套件 364p+2sub exit=0；全量 r47 见 pytest-full-r47.log。

### 3062dc7 CI 门复跑证据（整体层 8203918596 语义项通过+CI 红归因）

- **首跑实红归因**（F4 8203922400 独立归因一致）：35e 掩码账号清单首红→限流桩占 9193→36h 继发相撞；本头 diff 无 OAuth/tray/启动器（生产无 R4c-a 调用点），非本头产品缺陷面。
- **同 SHA failed-job 重跑**（run 52640097602）：product-e2e **pass 1m32s**（35e 不复现）——四项全绿：af-mainline ✓ / impl-line-gate ✓ / product-e2e ✓ / test-build ✓ 13m14s。
- 待整体层同头 CI 点核；R4c-b/c 不开。

### R4c-a 段收口进展（整体层段票通过）

- **整体层同头 CI 点核通过+段票更新为通过**（8203918596 更新，直核同 SHA 3062dc70 attempt2 completed/success 四项全绿，PR head 未变）——段可收束。
- **待 Mac 同头票**；R4c-b/c 不自动开工，后续合入遵守最终 watcher 门。

### R4c-b 旧入口归一接线（开工；F4 8204112146+整体层段票+CI/Mac 同头门齐）

- **范围**（r4c-design.md §0/1/3/3.1/3.3/5/6，F4 令）：统一 `_managed_reclaim_face` 与同源 reader（engines 调用点传 self._stat_reader/self.occupancy_prober）；入口矩阵 stop/uninstall worker/converge_orphan_uninstalls/reconcile 进程+Docker/idle/sleep/wake/adopt（受管 adopt 恒拒零写零信号）。可恢复回收事务（§3.1）：CAS reclaiming→收据→账面→物理删租约最后；恢复每次重核四件（同代身份/实际退出双核/资源 ≥2 异源/同代 CAS），不凭收据推断，绝不重发信号；收据三态（未发/结果不明/已核退场）。正常 stop 保留实例记录与 device 声明；显式 orphan 独立可见路径三态；记录在+无 lease/entry 不自动 orphan。进程 identity 五键/容器四元组+DeviceRequests。红线：无绕过 verifier 删除原语；allow_reclaim=True 生产可执行+注释零字面（device_contract 注释清理）。测试矩阵：崩溃点/重入/新代接管/畸形账/读器异常/收据三态/信号零重复。
- R4c-c/真实硬件/整版发布不开。ETA：~4h（现状盘点 15m+设计 20m+入口矩阵 TDD 90m+事务/恢复矩阵 60m+全量/CI 30m）；分段提交，约半程巡检。

- **分段提交 1（事务原语）**：host_leases `mark_reclaiming`（CAS：state==lease/pending_* ∧ 行身份匹配才置 reclaiming={generation,actor,marked_at}；同代已标=重入幂等 already=True；他代标记/异身份/无行/活跃预留=LeaseConflict 零写）+ `release_reclaimed`（**四重绑定**：行身份+标记属本代+**verifier 结论收据在案**（attempt=="confirmed_exit" ∧ 收据同代）才物理删；任一不符零写零删——新代接管后旧代恢复不动新代账）。负例=无标记/无收据/陈旧标记/他代冲突/异身份；正例=标记幂等+confirmed 删行+新代可再预留。

- **分段提交 2（受管 stop 事务全序）**：engines `_managed_reclaim_stop`（§3.1 全序：identity 先验（记录/行/端口同代漂移防）→CAS mark_reclaiming→收据三态（未发→发信号；sent→不重发；confirmed_exit→跳信号）→退场双核现核（进程 holder_verdict/docker inspect Running）→资源 ≥2 异源（compute_apps+port_check 同源现采）→identity 三面现核（entry/记录/行）→收据 confirmed→账面摘除→release_reclaimed 物理删最后）+完成终态重入 already_stopped（§5 三桶 a）+wake 显式受管阻断（不依赖 stop 抛错）。RED 迁移：旧 stop 阻断测试→事务完成钉（记录/声明保留+新代可部署）；idle reaper→事务完成路径。负例=资源未释放保留阻断（标记+收据 sent 在）/identity 漂移零信号零写/信号零重复/重入。

- **分段提交 3（reconcile 面+安全扫描七项）**：`_managed_reclaim_reconcile`（恢复面/已退收口/defer 维持/§5 三桶 completed_record·recovering·orphan_record 可见不静默）+`_finish_reclaim_transaction` 共享完成段+`_alive_occupancy_verdict` 同族核。安全扫描 7 项：③admission_ready 拒 reclaiming 行（fail-closed 不吸流）①信号前 holder 双核守卫（entry/行 holder 一致+holder_verdict alive——PID 复用零信号）②docker 信号前 inspect 全证据核（_inspect_payload_verify Id/标签代/端口/设备绑定）⑤sent 收据 durable 先于信号 ④跨代收据无效化 ⑥资源核按声明卡过滤（他卡行不阻断；声明卡非法阻断）⑦收据独立目录 receipts/。

- **分段提交 4（收尾）**：docker reconcile 受管面接线（恢复/收口/defer 复用统一面）；device_contract 过渡闸 default_reclaim_guard 删除（verifier 面取代）+生产/测试 allow_reclaim 字面全清；静态门 `scripts/check-allow-reclaim.sh`（生产模块零字面，可执行+注释均不留）入 ci.yml gateway pytest 后（R4c-b 静态门）。

### R4c-b 点核返修轮（整体层 8205700450 六组 + 补充票 8205808144 五项）

- **①A 信号唯一领取**：`claim_signal` 原语（decision lock 内首领取者得 signal_owner；非 owner 只恢复核不发信号）——双 root 并发 signal_count=1 负例。
- **①B 前置守卫先于 sent**：holder 双核/docker inspect 全证据核全部移到 sent 前——guard 失败=not_sent 零收据；sent（行内持久 persist_receipt+文件副本）后信号前崩溃=结果不明不重发。
- **②完成段可恢复**：收据持久化 resource_key（行内 reclaim_receipt+文件副本）；release 失败→409 恢复重试（entry 摘除后重入按持久收据 resource_key 定位行——不误报 already/completed）；三桶/重入分类全核收据同代（跨代收据不分类）。
- **③Docker 寻址**：stop 按已核 container_id（inspect 全证据核后）+reconcile docker 面 inspect 全四元组核（不可读/身份缺→defer 不凭 name not-running 收口）；进程 reconcile 补 row.port==spec.port 同代核。
- **④release 持久收据绑定**：row.resource_key/state/root/instance/generation+**完整 mark**（与行 reclaiming 全 dict 相等）+**行内持久收据** attempt==confirmed_exit 同代——伪造临时 dict/错 mark/跨代/收据不在零写。
- **⑤共享目标卡资源判定**：`_target_card_free`（stop/reconcile 同源——他卡行不阻断，本卡行/不可观测/声明卡非法阻断）。
- **⑥orphan uninstall 接线**：packs converge 受管分支→`mgr.managed_reclaim`（公共入口）统一事务——verifier 通过→removed；不齐→failed+pending_reclaim 保留。
- **扫描五项**：①收据损坏≠missing（_ReceiptUnusable→409 零写零信号）②entry 身份/指纹前置信号前（漂移零信号）③handler uninstall pending_reclaim 不吞（409 保留声明可重试）④idle reaper 结构化错误面（last_reap_errors engine/error/code）⑤静态门 grep rc 显式（>1 门红）。小项 EOF 清理。
- 验证：host_leases 41p+wiring 110p+七套件 316p+143p exit=0；全量 r49 见 pytest-full-r49.log。

- **推送扫描三项（8a22331 后）**：packs converge 安装快照核先于回收路径（声明漂移=failed 保留）；信号临界区前最后 holder 双核（TOCTOU 闭合——abort 零信号）；reconcile docker 退场结构化（显式 bool Running=false+四元组核独立+not-running 仍核 Id 同代）。验证：143p exit=0；全量 r50 见 pytest-full-r50.log。

### R4c-b 返修③轮（整体层 8207054716 六组 + F4 同票①-⑥，a936278 同头）

- **①B/F4① guard 失败撤 sent**：最终 holder 双核（hv_final）失败=**确定未发信号**→`retract_signal` 原语（sent 改写 not_sent+释放 signal_owner，owner 亲证未发才可撤；非 owner/已 confirmed=拒绝零写）；docker stop 失败=结果不明（可能部分生效）→sent 保留走恢复面。F4 卡死行（claim 在收据缺=可证未发）→claim_and_persist 接管规则。
- **F4① claim+sent 原子**：`claim_and_persist` 原语（同一 decision lock 单次落盘——无「领取在而收据缺」窗口）；①A 并发唯一信号保证改由原子事务承载（裸 claim 不再是生产形态；双 root 负例同步迁移为 claim_and_persist 形）。
- **③ 状态迁移绑定**：`persist_receipt` 迁移规则——sent 须 signal_owner=领取者（首写或 not_sent 重试）；confirmed_exit 须行内 sent 在案且 signal_owner 链一致（不可重写）；其余 attempt 拒绝。`claim_signal` 核完整行身份（root/instance/generation/标记同代）。`release_reclaimed` 增 owner 链防御（两侧在册即须一致）。整体层实证旁路（直接 persist confirmed→release 删行）负例闭合。
- **② 实例记录携 resource_key**：`new_instance_record`/`bump_generation` 增 resource_key（发电路径恒传；记录自 reserve 起必持久）；docker 形 commit 后 container_id 入记录（写失败=恢复面 defer fail-closed，不阻断已提交对象——Ruling：尽力副本在此可接受因缺失只致 defer 不致误完成）。`_finish_reclaim_transaction` 文件副本 OSError→**不摘 entry** 返 False（可恢复阻断）；stop/reconcile 定位链=entry key→**记录 resource_key**→文件收据 rk。幂等完成段：行内 confirmed 已在（release 失败重入）沿用不重持久。
- **④ Docker 退场核**：stop 信号后退场核按已核 cid（链 signal_cid→entry→记录持久 cid；全链无 cid=409）；reconcile Running=False 同核持久期望四元组（_inspect_payload_verify 增 require_running——Id/af.instance/generation/HostPort/DeviceRequests 双态同核；缺 persisted expected identity=defer，不得 name+not-running 收口）。
- **⑤A handler 受管失败不吞**：engine_handlers uninstall stop 失败——pending_reclaim 或 is_managed_object=True→按 exc.http/code 显式回执（502 形负例）、包保持 removing 恢复态、声明保留；非受管 legacy 尽力语义不变。**⑤B packs removed 摘声明**：managed 成功分支 engines.pop（CAS 写成功后才落 removed 不变）+action="uninstall" 传入（与正常 stop 保声明区分，收据 action 面同记）。
- **⑥ reconcile 损坏收据**：_ReceiptUnusable→`managed_deferred receipt_unusable`（保留现场不归 orphan）；有效 JSON 非 dict 同判不可读（_read_reclaim_receipt 形状核）。小项：reconcile 定位后尽早核 row identity（记录 vs 行同代同身份）——异身份先 defer 零现场探针。
- 验证：RED 15 负例（host_leases 5+wiring 9+packs_http 1）全数先红后绿；host_leases 46p+wiring 158p+packs_http 25p+block5 exit=0；全量 r51 见 pytest-full-r51.log；静态门 allow_reclaim 零字面 OK。
- **CI 返修（Mac F4 同头定点）**：96f55c1 product-e2e/test-build 红——reconcile
  完成段回执 f-string 表达式跨行（PEP 701，3.11 内嵌运行时 SyntaxError，
  本机 3.13 不可见）。38383d9 修：owner/reason 局部变量化；全 gateway 模块
  +tests 以仓内 3.11.18 py_compile 全数通过（新增本机门禁手段）。

### R4c-b 返修④轮（整体层 8209308884 三组 + F4 同票/追加 8209367197）

- **① verifier 绑定与 confirmed 不可回退**：claim_and_persist 在 confirmed 行上拒绝（already_confirmed 零写——verifier 结论不可被领取面降级/换 owner）；reconcile confirmed 行恢复=纯收口（不重领信号不重写收据，owner 链保持——spy 负例钉死）；sent 行恢复同不重领（只重核退场）。完成段 release 用 **claim/标记时捕获的 mark_held** 全等核（并发改写 mark → release 拒绝零删可恢复；intruder 负例）——完成时不重读最新 mark 充当持有标记。Ruling：账本层无法自证 GPU 退场——verifier 约束落在统一事务路径（唯一写入 confirmed 的代码段）+原语层迁移/owner 链/捕获 mark 三重结构绑定。
- **② docker 退场 fail-closed**：_docker_inspect_running 形状严格（{}/Running:null=ProbeError 退场不可判定，不解释为 False）；新共享 _docker_exit_verdict（按完整 CID inspect 全载荷+State dict/Running 显式布尔+四元组身份核 require_running=False）——stop 退场核与 reconcile 同判据（stop 畸形/不符=409 保留租约；reconcile=defer）；stop guard 面期望身份链=entry→记录持久 cid、目标 uuid=声明→记录 resource_key 派生（index→已核 UUID 映射；entry 缺失恢复面负例+正例）。已核 CID **首检即入实例记录**（提交前创建容器的恢复定位；写失败=恢复 defer fail-closed；提交后富集幂等）——OwnershipBusy 提交写失败用例证记录含 cid+reconcile 按 cid 寻址。受管完成段移除**已核停机容器**（rm 按 cid，confirmed 持久后、entry 摘除前；rm 失败=可恢复；恢复面 confirmed+对象不存在=已核退场一致态 allow_missing）——正常 stop 后同名重启用例（固定 --name 不被残留顶死）。
- **③ 资源证据严格**：port_owner 退出码严格（rc=0 解析/rc=1 确定无占用/rc≥2 工具失败 ProbeError——rc=2 空输出不得当空闲，单测钉死）；_normalized_occupancy 拒非 canonical uuid 行（整面按不可观测 None——非法行不得当「他卡」放行）；stop=409 保留租约/reconcile=recovering 保留行（两入口负例）。
- **④（F4 追加 8209367197）**：直接卸载 es=None 仍受管——handler 前置 is_managed 分流走 managed_reclaim（持久身份恢复；证据不足=pending_reclaim 409 保留可恢复态，不报 removed）；es=None 隔离 HTTP 回归（reclaim spy=1+409+removing）。5A 用例迁移为 patch managed_reclaim（handler 受管面已直连统一回收面）。
- 验证：RED 12 负例先红后绿（host_leases 1/wiring 10/packs_http 1）；全量 r53 见 pytest-full-r53.log；3.11.18 py_compile 全过；allow_reclaim 零字面门 OK。R4c-c 暂停。

### R4c-b 返修⑤轮（整体层 8210729022①② + F4 ⑤结构纠正，44efe14 同头）

- **① 唯一受约束完成入口**：host_leases 新原语 `reclaim_completion`（单一 decision lock 段）：**事务归属先核**（行身份+原 CAS mark 全 dict 相等——先于一切副作用，标记变动=零写零回调）→**入口内实际执行** verifier（exit/resource/identity 三回调，缺任一/非 callable/非真/异常=零写原账字节不变）→**顺序协调可恢复阶段**：confirmed 收据行内持久（sent→confirmed/confirmed 幂等沿用；绑定本次 mark/signal_owner/verifier 结论——调用方 attempt 字段不信任）→container 阶段→ledger 阶段（回调收最终收据）→**物理删行最后**。persist_receipt 一律拒 confirmed（confirm_via_transaction_entry）；**release_reclaimed 公开删除原语移除**——收据仅恢复定位，删除授权只经由本入口。
- **② 完成副作用全部后置**（F4 纠正采纳）：rm/文件副本/记录完成标记/entry 摘除全部移入入口阶段回调（授权后才发生）；stale mark=全链零副作用（docker rm 零调用+entry 在+行/文件收据字节仍 sent——负例钉死）；任一阶段/删行写失败=保留阻断（行内 confirmed 在=恢复定位），同代重入 verifier 重跑+阶段幂等+删行（冷启动恢复负例）。
- **架构迁移 Ruling**：8207054716②「副本失败不进 entry 摘除」在新架构下由 ledger 阶段内序保持（副本→标记→entry 摘除，失败阻断且删行未发生）——语义等价 stronger；完成定位主信号移至实例记录 `reclaim_completed` 必持久标记（三桶面/already_stopped 面先查），文件副本降为次级定位（写失败不阻断已授权完成，不再可能 stranded）。8207054716② release-failure 中间态消失（入口内序替代），恢复语义=sent/confirmed 行+阶段重入。
- **迁移**：release_reclaimed 三个专测删除/改写（语义入 ReclaimCompletionEntryTest 七负例）；confirmed-row/copy-failure/release-failure 三接线用例 premise 迁移；锁内回调有界（docker rm 有界 timeout/纯文件写/无宿主锁重入）。
- 验证：RED 原 7+接线 5 先红后绿；核心五套件 280p；全量 r54 见 pytest-full-r54.log；3.11.18 py_compile 全过；静态门 OK。R4c-c 暂停。

### R4c-b 返修⑥轮（整体层 8211658691 两阻塞 + F4 巡检两项，a3ce4f2 同头）

- **①冷启动恢复优先**：stop no-key 分支重排——同代行在=恢复优先（entry 重挂/事务续行），reclaim_completed 标记/文件收据 already_stopped 判定仅在**确认无本代行**后；跨代行仍 409 不碰新代。冷启动负例：最终删行落盘失败注入→重建 EngineManager→stop 走恢复完成（非 already_stopped）。
- **②入口以原始读器自跑核验**（新模块 `reclaim_txn.py`，层序 engines→reclaim_txn→{host_leases, device_contract} 无环）：注入 stat/exists/occupancy/port/docker/record/entry/receipt_file **原始读器**，入口锁内以当前行自跑退场（process=holder_verdict/docker=inspect 全载荷四元组）、资源（target_card_free+port）、同代身份核——不消费调用方布尔 verdict。纯核验面下沉 device_contract（inspect_payload_verdict/target_card_free，engines 保留别名）。
- **③容器阶段真伪核**：rm 读器+**事后 inspect 验缺席**（rm 报成功但 inspect 仍见同 CID/不可判定=不删行——负例钉死）。
- **④账面落定核对**（F4/整体层：不只认布尔返回）：ledger 回调执行后以 record（完成标记==final 收据）/entry（已摘）/receipt_file（confirmed）读器核对持久化结果——「回调报成功未落账」负例=保留租约（行内 confirmed=恢复定位），重入落定后删行。
- **⑤配置指纹绑定**（F4 巡检：entry 缺失面不豁免）：完成点经 record 读器实核实例记录——同代+规范化配置指纹与本次声明一致（spec_fp=entry 面发射时绑定/无 entry=spec_device_key 重解析）；缺证/漂移=identity_* 拒绝保留租约。接线负例=同端口指纹漂移拒绝/正例=同配置完成。
- **Ruling（ledger 回调可信边界收窄）**：账面执行仍为回调（engines 域文件/存储写），但其完成**证据**=三个原始读器的事后核对；「只凭 True 删行」路径已闭合——§3.1「账面先落定、删行最后」由阶段序+落定核对承载。
- 验证：入口负例 10+接线新增 2 先红后绿；核心五套件 285p；全量 r55 见 pytest-full-r55.log；3.11.18 py_compile 全过；静态门 OK。R4c-c 暂停。
- **⑥安全复核补强（自动安全评审采纳）**：stop 预检/完成面**声明规范化指纹恒重算**（spec_device_key+canonical）——与记录/entry 双核，陈旧 entry 存量不得替代现声明核验（同端口漂移声明=零信号零写负例）；持久形 docker 而声明非 docker=形态漂移完成拒绝（reconcile 负例）。全量 r56。

### R4c-b 返修⑦轮（整体层 8213581255 三阻塞 + F4 对码确认，0c35d4b 同头）

- **① 旧布尔回调入口移除**：host_leases.reclaim_completion（⑤轮布尔形）删除——生产只留 reclaim_txn 受约束原始观测入口；ConfirmedImmutable 正例迁移（gpu 键+landed 读器形）；「旧入口不存在」断言钉死。
- **② 副本全等核**：reclaim_txn 账面落定核对升格——文件收据须与本次 final 收据**全 dict 相等**（同身份/同代/mark 绑定随全等成立）；负例=标记/entry 面见证本次 final 而副本为他实例他代旧 confirmed → ledger_not_landed 保留租约不删行。
- **③ target_card_free 全观测校验**（判据责任下沉）：非 list/行非 dict/pid 非 int（bool 拒）/uuid 非空 str 且非 canonical → unknown（None），不当作他卡放行；他卡合法行不阻断。直注畸形观测全谱（缺 uuid/非 dict/非 list）两入口原账字节不变回归（stop 409 零写+reconcile recovering 行等值）。
- 验证：RED 3（旧入口存在/旧副本放行/畸形行 True）先红后绿；核心五套件 289p+畸形全谱回归；全量 r57 见 pytest-full-r57.log；3.11.18 py_compile 全过；静态门 OK。R4c-c 暂停。
- **⑦Mac 票补强（8213982847⑤①）**：spec_device_key 三调用点（stop 预检/完成面/reconcile 先验）统一沿用 manager.device_runner/_platform seam（同启动侧；保留 Darwin NVIDIA 声明不支持边界）；entryless reconcile 身份先验前移——声明指纹/形态核置于 CAS/reclaiming+sent 之前（全新行漂移=零置位零收据零信号；恢复面漂移=原账逐字节不变不推进）；occ=None 夹具改真未知（None≠空表 free）。

### R4c-b 返修⑧轮（整体层 8215082169 + F4 同票 + Mac 8215284301 两项并入，6f7496d 同头）

- **①已明确缺席不重发 rm（confirmed 冷恢复收口）**：`_docker_exit_state` 升三返回 (exited, absent, err)——absent=True 仅 confirmed 在案且本轮 inspect 报 No such object（=原 CID 明确缺席已核）；容器阶段 absent→**零 rm** 直接进账面阶段（资源/身份/mark/账面落定/删行全序照走）；同一 CID 仍在（②已核本代四元组+Running=False）才 rm；inspect 不可判定=保留租约。
- **②rm 退出码/文案不构成证据**：容器阶段删除 rm stderr 文案判定（container_rm_failed 的 No such object/No such container 差异分支移除）——rm 异常/非零退出一律不裁决，缺席证明只由事后 inspect 给出；rm 后 inspect 仍见同 CID/不可判定=container_still_there 保留租约。评审隔离假件复现的「命令文案差异→永久回收阻断」闭合。
- **③Mac 票 8215284301 并入（测试侧）**：reconcile 四元组夹具 craft 的 spec_device_key 补 platform="linux"（与测试 EngineManager 同源；darwin 默认解析 normalized=None→指纹漂移）；A 缺 CID/B 合法/C 身份不符三对照保持；生产平台边界未动。
- **④docker 形删行失败冷恢复正例（wiring）**：首次完成 rm 成功→最终租约落盘失败（confirmed 保留）→重建 manager 重入→原 CID 缺席→**零 rm**→账面/身份核照走→删行释放。对旧代码实证 RED（重发 rm 1!=0）；entry 级正例（confirmed+已移除+冷恢复、零 rm 调用+账面照走+删行）与两不可判定负例（②退场核 daemon 错误零副作用保留 / rm 后 inspect 不可判定 container_still_there）同轮入。
- 验证：RED 先红（entry 级 cold_recovery 正例复现 container_rm_failed；wiring 级零 rm 1!=0）后绿；wiring+leases 190p；全量 r59 为 2312 passed、1 skipped、111 subtests，exit 0；3.11.18 py_compile 全过；allow_reclaim 零字面门 OK。
- **R4c-b 段收口（仅 a394c0cb3f94712d4ef57ad7102691a1c03d923d）**：整体层票 8216453183（独立五套件 332 passed；Docker 定向 41 passed，与前者重叠）；Mac 交接面票 8216571968（Darwin 原样七套件 397 passed，exit 0）；同头 CI 四绿。Mac 为隔离账本及 Docker 假件验证，不是真容器或真机验收。双票仅覆盖本段；R4c-c 仅允许迁前审视及方案细化，Darwin 现场证据最低充分集待双席确认后才接线；真机、合入、发布及 P2 均未放行。
- **R4c-c 审视草案**：`r4cc-review-draft.md`，基点 a394c0c，状态草案／阻塞接线。依 F4 与整体层预审意见逐项列 A01–A12，分开发射预算与回收释放，明确静态净上限非实时余量；独立释放证据来源、同代去重及旧行兼容／回退均待双席裁决，未获许可不得接线。草案提交不代表设计定稿。

### 0.1.70 交接、发布与双端生产随升回执（2026-12-31；Mac 接管执行）

- **主体切换（§4）**：按用户 2026-12-31 14:50 / 15:26 明确裁决，PR #256 由 `vince-pc` 交接至 `mac`（已核 HEAD `79baf0557ae545350516f006f15468da532e5064` 与 `vince-pc` `/tmp/af-p1` 干净工作树一致；`origin/main` 祖先 `b70914f753e636ce05416a38e3b37201c514a269`、`scripts/check-mainline.sh` RC=0、CI 四项全绿；交接回执落 [PR #256 comment-8247608666](https://github.com/vincentlau2046/atlasfabric/pull/256#issuecomment-8247608666)，PR 认领头已更 `owner: mac` 并 ping `vince-pc` inbox）。
- **合入与双端制品对拍**：PR #256 标 ready 并合入 `main`，唯一合并提交 **`1389e17d3915ea02e0d4bd57cf737cc1bce8f46f`**（与 `79baf05` 代码零差异）。Mac（`darwin-arm64`）与 `vince-pc`（`linux-x64`）分别在隔离 worktree 独立重建 `atlaswork-atlasfabric-0.1.70.tgz`，四值逐字节完全一致：
  - Full SHA256：`3c73453f475e32a0d0ae6c741e4434ef006556853b26c8592c914757836fcd81`
  - Tar-layer SHA256：`f6e7a1b19c80bd27184257c66523fa8e6591b6c2681170c85f29721161402c12`
  - Size：`61011110` bytes
  - SRI：`sha512-NDfNAfX5xKS6cKjKJY6lu6qqu37fVsxlyZs5pfpoA0DrPrfafd9SHn0s1QuXX2+bl0h4B8MNUTs+Ohk8FBmrUA==`（shasum `bee7908cf479e07a2b3a95eb10577d214fcdc450`）
  - Mac 端 `scripts/acceptance/product-e2e.sh` 全量通过（`PASS 70 / FAIL 0 / SKIP(platform) 3`，末行 `PRODUCT-E2E PASS`，RC=0）。
- **发布与 npm 三验**：`npm --userconfig ~/.ssh/npmrc-atlas publish --dry-run` 通过（RC=0）→ 注解 tag `v0.1.70` @ `1389e17` → GitHub Release `v0.1.70`（`isDraft=false`，上传验收原件 tgz + `.sha256` 并回读 digest 一致）→ `publish.yml` Run [`52924020268`](https://github.com/vincentlau2046/atlasfabric/actions/runs/52924020268)（13m0s）全部通过。npm 三验全 PASS：① packument `dist-tags.latest=0.1.70`、`time=2026-12-31T07:44:22.889Z`、`dist.integrity` 与 `dist.shasum` 逐字一致、`dist.attestations` SLSA 证明在册；② 正源 tarball 下载（CDN 传播滞后约 4.5 分钟后收敛）与验收原件逐字节一致；③ Mac 隔离根/端口 9196 装机冒烟 `healthz`/`status`/`doctor`/`console 200` 全绿。
- **双端生产随升（`0.1.69 → 0.1.70`）**：
  - **Mac**（`127.0.0.1:9200`，`~/.atlasfabric`）：停服备份 `mac-before-0.1.70.tgz`（0600，保留 `0.1.69` 回退包）→ 全局安装验收原件 → 启服核验 `installed_version=0.1.70`、`runtime_marker_version=0.1.70`、`runtime_error=null`、PID `29583`、3 个云端 upstream 保留、`/healthz ok`、控制台 `1646362 B` 200、托盘进程 `29584`/`af-tray-helper 29585` 正常。
  - **vince-pc**（`127.0.0.1:9200`，`~/.atlasfabric`，systemd 用户服务 `atlasfabric.service`）：`systemctl --user stop` → 备份 `linux-before-0.1.70.tgz`（0600，保留 `0.1.69` 回退包）→ 全局安装至 `~/.npm-global` 并调用 `lib.ensureRuntime` 重解包刷新运行时版本戳（`extracted=true`）→ `systemctl --user start` → 核验 `active`（PID `3027984`）、`installed_version=0.1.70`、`runtime_marker_version=0.1.70`、`runtime_error=null`、`capabilities.gpu=true`、`/healthz ok`、控制台 `1646362 B` 200。
- **未完成专项诚实保留与后续闸门**：Linux 真卡 L03 正向与首次发射中断（已有私有不可达 socket 子项 `comment-8242365990` 与自有真实容器错身份子项 `comment-8246717118`）、Mac 本地推理专项（M02/M03 与 R4c-c）保持延期/待验，不宣称 PASS；按 2026-12-29 裁决（#258），`0.1.70` 发布后暂停 `0.1.71/P2` 开工，待后续增量复核与明确开工确认。

### Wave 0 前置解闸与 L03 真机双缺陷捕获（2026-12-31，用户裁决全权推进）

- **版本线统一**：按用户 2026-12-31 裁决，AtlasInfer 无 `0.3.0` 版本线，统一沿 `0.2.x` patch 线迭代；PR #257 已关闭归档，PR #259 按整体层 4 项必修整改并通过四门 CI 合入 `main`（`663a57c`）。
- **环境卫生与 L03 真机演练**：已清理 `vince-pc` 14 个遗留 `_stub_engine` 进程；在真实 Docker 29.1.3 + RTX 5090 D 隔离演练中通过受管容器真实启动/全字段 inspect 及 K03 跨根零写零信号，并**实机捕获 `0.1.70` 两处 P0 缺陷**：
  1. `engines.py:466`：`nvidia-smi --query-compute-apps=pid,uuid` 在真实驱动下恒返 `RC=2`（正确字段应为 `gpu_uuid`）；
  2. `device_contract.py:597`：真实 Docker 停机后清空 `NetworkSettings.Ports`，退场复核未回查 `HostConfig.PortBindings` 导致合法停机恒报 `409 pending_reclaim`。
- **双端资产登记与安全/观测定稿**：见 [p2-prereqs-and-r4cc-decision.md](p2-prereqs-and-r4cc-decision.md) 及 [platform-requirements.md](../../platform-requirements.md)（完成 L01 `atlasinfer:0.2.26-sm120a` + 候选双模型登记、M01 Apple M3 Pro `llama-server b12361` + `Qwen3-4B-Q4_K_M.gguf` Metal 实测与 `footprint -p <PID>` 观测实证、P2 只读 `0600` `--config FILE` 无明文令牌安全设计）。
- **后续实施序**：`0.1.71`（修复上述两处 P0 真机缺陷 + G4 双协议原生直通与防伪造头回归 + 真机 L03 五场景全过）→ `0.1.72`（P2 双端真实引擎受管接入 + 令牌文件注入 + Mac R4c-c/M01–M03 & Linux L01–L02）→ `0.1.73`（P3 三入口统一受管资格与零出站）→ `0.1.74`（P4 只读 9 字段 RSI 诊断与原生契约）。

### 0.1.71 实施与 Linux L03 五场景真机实证（2026-12-31；分支 `feat/p1-hw-fixes-and-g4`）

- **代码改动（TDD RED→GREEN）**：
  - `engines.py`：`nvidia-smi --query-compute-apps=pid,uuid` 修正为 `pid,gpu_uuid`；
  - `device_contract.py`：`inspect_payload_verdict(..., require_running=False)` 在容器已停且运行时 `NetworkSettings.Ports` 为空时，回查 `HostConfig.PortBindings` 并保持严格结构/端口核验（在跑容器仍严格核验运行时 `NetworkSettings.Ports`）；
  - `engine_handlers.py` / `server.py` / `pools_http.py`：本地引擎声明新增可选 `openai_native: bool`，与 `anthropic_native: true` 同时声明时直连与路由池对 `/v1/chat/completions` 与 `/v1/messages` 均原生直通（缺省零破坏兼容）；
  - `tests/test_p1_hw_fixes_and_g4.py`：6 组 TDD 回归（含无密钥零鉴权头及伪造 `X-Atlas-Rsi-Probe` / `X-Atlas-Admin-Token` 头零透传验证）。
- **Linux RTX 5090 D + Docker 29.1.3 真机 L03 五场景全过**：
  1. 真实默认 `_probe_occupancy()`（无覆盖）成功经 `pid,gpu_uuid` 采得 4 条桌面 GUI 占卡记录并按 fail-closed 拒启；
  2. 真实 Docker 29.1.3 受管启动 + 全字段 inspect + 租约提交通过；
  3. K03 跨根争抢（Root B 409 拒启，租约目录与 Root A 零写改，Root A 容器不受扰）通过；
  4. 真实 Docker 受管 `stop()` 成功停机并释放 GPU 租约；
  5. 中断恢复演练：① 容器在跑且账本丢失时 `reconcile` 维持 `managed_deferred` 保留租约；② 外部停机致真实 Docker `NetworkSettings.Ports={}` 且保留 `HostConfig.PortBindings` 后，`reconcile` 经回查严格核验完成 `reclaimed` 租约释放，随后复启/复停净收尾（遗留容器=0，遗留测试镜像=0）。
- **0.1.71 正式发布与双端生产随升回执（2026-12-31）**：
  - PR #262 四门 CI 全绿合入 `main`（`c134d0822a473d6703cae4cba6e52f8a4dcd4193`）；Mac 与 `vince-pc` 独立重建逐字节一致（Full SHA256 `f9828324ce4414c10b5319850a922263e832be4cbfabae804bbea96afe32bb39`、Tar-layer SHA256 `21677233fe57f37a3f4666b2fe86dffcaa2d90ffa2b16b1d5af70cfc0784d56b`、Size `61017587` B、SRI `sha512-AmRCibjG7c1qiQbJ/RVmBN9lWMVmfMWAmNyXYag4xN+AooS/ZAL00Lo8G9O3s7S0SJO9cpelNNoYjLAkV+FIKw==`）；Mac `product-e2e.sh` 全量通过、`npm publish --dry-run` 通过；注解 tag `v0.1.71` + GitHub Release `v0.1.71` + `publish.yml` Run `52937842973` 成功（首轮 Run `52937617892` 遇 Sigstore Rekor 瞬时 409 重试即过）；npm 三验全 PASS（`latest=0.1.71`、`time=2026-12-31T09:26:34.419Z`、tarball 逐字节一致、隔离根 9197 冒烟通过）。
  - 双端 0600 备份后平滑升级 `0.1.70 → 0.1.71`：Mac（PID `48398`、`installed=0.1.71`、`runtime_marker=0.1.71`、3 上游保留、托盘正常）与 `vince-pc`（`atlasfabric.service` active PID `3073341`、`installed=0.1.71`、`runtime_marker=0.1.71`、`capabilities.gpu=true`），已写 `vince-pc` inbox `release-done`。

### 0.1.72（P2）实施与双端真机全链实证（2026-12-31；分支 `feat/p2-managed-engines-readiness`）

- **代码改动（TDD RED→GREEN）**：
  - 新增 `readiness.py`：`/v1/models` 有界无重定向探针与三态模型级证据（`matched`/`mismatch`/`unverifiable`）、非符号链接+SHA256 资产校验（K05）、Mac `llama-server -lv 4` Metal 层卸载证明（同代日志偏移隔离、拒 CPU-only `0/N`）、AtlasInfer `0600` 配置文件无明文管理令牌管理及独立管理口探活；
  - `device_contract.py` / `reclaim_txn.py` / `engines.py`：Mac `device.domain="darwin-unified-memory"` 接入（CUDA uuid/index 仍 fail-closed），落实 M02 发射预算闸（不重复扣系统预留、高压与未知拒启）与 R4c-c 独立释放核验（`footprint -p <PID>` + `ps pgid` + `holder` + `port`）；Linux `managed_adapter="atlasinfer"` 落实非 root `--user uid:gid`、`--read-only --tmpfs /tmp --cap-drop=ALL`、`--stop-timeout 90`、回环双口（`127.0.0.1:<data>:8080` + `127.0.0.1:<admin>:8081`）、`0600` `--config /run/af-secrets/serve.conf` 零 `-e`/零命令行令牌及停机原子清理、管理口降级隔离数据面（L02），以及显式可选的工作站桌面 GUI 占卡白名单策略（缺省仍 fail-closed）；
  - `packs_catalog.json` / `packs.py` / `engine_handlers.py`：新增正式目录条目 `llm.llama-cpp-metal` 与 `llm.atlasinfer` 及安装期预置资产/参数校验与模板装配；
  - `packages/console`：`LocalWorkbench` 只读展示模型就绪、管理口健康与 Metal 层卸载徽章；新增 `tests/test_p2_managed_engines.py`（12 项）与控制台 Vitest 回归（560/560 通过）。
- **双端真机隔离演练全过**：
  - **Mac（Apple M3 Pro 36 GiB + `llama-server b12361` + `Qwen3-4B-Q4_K_M.gguf`）**：真实 M01/M02 预算与资产 SHA256 校验、Metal 卸载实证（`MTL0` `37/37` 层）、`/v1/models` 匹配与真实 `/v1/chat/completions` 200、M03/K03 跨根争抢拒绝零写零信号、R4c-c 真实 `footprint` + `pgid` + `holder` + `port` 停机释租约全过；
  - **Linux（RTX 5090 D + Docker 29.1.3 + `atlasinfer:0.2.26-sm120a` + Muse Glimmer 1.5 30B NVFP4）**：工作站桌面白名单策略放行并启动加固非 root 只读容器（`ReadonlyRootfs=True`、回环双口、`0600 serve.conf`、`docker inspect` 零令牌命中）、`/v1/models` 匹配 + `:admin/v1/status` 正常、双协议（`/v1/chat/completions` 与 `/v1/messages`）真实推理 200、受管 `stop()` 释租约+清理 `serve.conf`+显存回落基线（`1544 MiB → 1544 MiB`、遗留容器=0）。
- **0.1.72 合入与双端确定性对拍回执（2026-12-31）**：PR #263 四门 CI 全绿合入 `main`（`f593c34f908316d00b0cb286e2c2619db54230e3`）；Mac 与 `vince-pc` 独立重建 5 值逐字节一致（Full SHA256 `1b7797e11c9b548cd53bf973c1ffd14e86cae5429bcc3364f48e165e10576892`、Tar-layer SHA256 `b8603d289572cebdf0bc4d877265e274bf3043812199d11804d17d3e0e1eaf45`、Size `61070714` B、SRI `sha512-bNi954GEZjjYR96GUsi2/1V8Boxu5Wu0WlD3QwywauJuci39zIDOr4rp5dy+ftSp9YNfMsVIdSVyThnYHNUo3Q==`、Shasum `e4e95003e65457dd2a987700111346c5f7380512`），Mac `product-e2e.sh` 与 `npm publish --dry-run` 通过，注解 tag `v0.1.72` + GitHub Release `v0.1.72` + `publish.yml` Run `53009659085` 成功；npm 三验全 PASS（`latest=0.1.72`、tarball 逐字节一致、隔离根 9197 冒烟通过）；双端 0600 备份后平滑随升 `0.1.71 → 0.1.72`（Mac PID `62633`、`upstreams=3` 全 `ok`、`tray=true`、控制台 `1647257 B`；`vince-pc` `atlasfabric.service` active PID `3380904`、`runtime_marker=0.1.72`、`gpu=true`、控制台 `1647257 B`，已写 `vince-pc` inbox `release-done`）。

### 0.1.73（P3）三入口统一受管资格、任务防串与零出站保障（2026-12-31；分支 `feat/p3-unified-eligibility`）

- **代码改动（TDD RED→GREEN）**：
  - `engines.py`：新增 `is_managed_spec(spec)` 与 `EngineManager.managed_eligibility(engine_id, spec, required_task="llm")` 单一真值函数，统一校验任务类型、运行账本在场性、租约/代际准入（`admission_ready`）、非睡眠/切换/排空状态，以及同代同实例 `model_evidence.state == "matched"`（换代过期或失配均拒绝）。
  - `cloud_handlers.py`：`_resolve_direct_target` 对受管本地引擎声明的裸别名强制锁定回落该受管本地引擎，停机/未就绪/证据失配/换代过期时绝不静默漂移至同名远程上游或云端（K07/K08 零出站）；非受管存量引擎行为零改动。
  - `server.py`：`_handle_inference` 引擎分支前置任务分类门（非 `llm` 返 `400 task_mismatch` 零转发）与 `managed_eligibility` 门（不满足返 `503 local_not_ready` 零出站，携 `reason`/`instance_id`/`generation`）。
  - `pools.py` / `pools_http.py`：`RequestRequirements` 增 `task="llm"`，`RuntimeView` 增 `local_model_tasks`，`select_pool` 显式以 `task_mismatch` 排除非 `llm` 本地候选；`_engine_runtime_states`、`_engine_ready`、`_pool_forward_once`（纵深防线）统一接入 `managed_eligibility`，确保池 `dry-run`、`/admin/pools/status`、`/admin/routing/explain` 与真实转发同真值。
  - `engine_handlers.py`：新增 `_managed_alias_conflicts` 登记门禁，`PUT /admin/engines` 与受管 `POST /admin/packs/install` 若受管裸别名与现有池名、启用远程上游或启用云模型裸名碰撞，一律返 `409 alias_conflict` 零写盘（K11）。
- **验证证据与合入对拍回执（2027-01-01）**：
  - `tests/test_p3_unified_eligibility.py` 6/6 全绿；核心网关回归 265 passed + `scripts/check-allow-reclaim.sh` 通过；
  - PR #264 四门 CI 全绿合入 `main`（`d3df11f276e36751ffaa6a434bf4ee96b44ff559`）；Mac 与 `vince-pc` 独立重建 5 值逐字节一致（Full SHA256 `e675a924a2c3a9fbb644fafeedc8bd5e777e08e11f13ceae075c8e6f51f95224`、Tar-layer SHA256 `fc6d3198e1d36692c811c8c5c00a58df0159b274108927411debff84941273a9`、Size `61084198` B、SRI `sha512-aXGIDzF308eMKD+nlA8572esqS6DfSj7+LWwJkA0QopWjpn9wzRq4aQ+XZ4tNzdQJLUMhpoTvX7qN2/qKzndIA==`、Shasum `4eeb645a7a7e95fdc5a9c0a5797434c1595983ed`），Mac `product-e2e.sh` 与 `npm publish --dry-run` 通过，已打注解 tag `v0.1.73` 并触发 `publish.yml`（Run `53085772467`）。

### 0.1.74（P4）只读 9 字段 RSI 诊断、原生契约守护与 Hint 第 4 步定型（2027-01-01；分支 `feat/p4-rsi-diagnostics`）

- **代码与契约改动（TDD RED→GREEN）**：
  - 新增纯只读叶模块 `rsi_diagnostics.py`（零 import `server`/`pools`/`*_handlers` 满足 K12 架构分层边界）：仅回环 GET `:admin/v1/status`、拒 HTTP 3xx 重定向、≤2s 超时、≤256 KiB 上限、读取 `0600` 受管配置文件管理令牌且永不外泄；严格输出 9 字段白名单（`deployment_id`、`runtime_generation`、`observed_at`、`collection_state`、`reason_code`、`engine_version`、`runtime_state`、`served_model`、`queue_depth`），按实机 `atlasinfer:0.2.26-sm120a` 样本映射 `build_version`/`state`/`model_id`/`queued_requests`，彻底剥离内部调试/配置/路径字段；零写配置、零写路由健康账本。
  - `server.py` 新增 `GET /admin/diagnostics/rsi/<id>`（`_guard_local` + `Cache-Control: no-store` + 可选 `?generation=<int>&instance_id=<str>`）；`docs/architecture/af-native-api-contract.md` 同步登载端点与 9 字段实机映射表，`tests/test_af_native_contract.py` 新增 `RsiContractRegistrationTest` 双向锁定。
  - `packages/console`：`engines.ts` 增 `RsiDiagnostics`/`fetchEngineRsi`；`LocalWorkbench.tsx` 增 `AtlasInferRsiPanel`，严格仅在 `spec.managed_adapter === "atlasinfer"` 时挂载，Mac 纯本地金属实例及通用引擎完全隐藏且零请求（L04）。
  - `docs/sdd/architecture-hints/progress.md` 完成第 4 步保留裁决（`keep`），Hint 四步计划闭环收束。
- **验证与 Linux L04 实机实证**：
  - 网关：`tests/test_p4_rsi_diagnostics.py` + `tests/test_af_native_contract.py` 10/10 全绿（覆盖实时 9 字段白名单、全 7 类负例注入、健康账本隔离与 K12 AST 分层边界）；
  - 控制台：`eslint`、`tsc --noEmit`、Vitest 562/562 + ui-kit 14/14 全绿（含 L04 Mac 零请求隐藏与 Linux AtlasInfer 渲染断言）；
  - **Linux RTX 5090 D + `atlasinfer:0.2.26-sm120a` + Muse Glimmer 1.5 30B NVFP4 实机 L04 演练全过**：实测 `GET /admin/diagnostics/rsi/ai_l04` 返 200 + `Cache-Control: no-store` + 严格 9 字段（`collection_state=ok`、`engine_version="0.2.26+0015d7881"`、`runtime_state="L0_ACTIVE"`、`served_model="glimmer-30b-l04"`、`queue_depth=0`），过期代查询返 `stale_generation`，配置 revision 与路由健康账本零改动，受管停机后 `LEFT_CONTAINERS=0`、显存回落基线 `1561 MiB`。
- **本地推理首期（P1–P4：0.1.70 → 0.1.74）全部代码、契约与双端真机验收项闭环**。

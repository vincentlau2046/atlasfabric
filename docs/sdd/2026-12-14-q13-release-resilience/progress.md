# SDD ledger — plan: docs/sdd/2026-12-14-q13-release-resilience/plan.md（#142，spec=roadmap-review 80f28cf 裁决版）

| 任务 | 状态 |
| --- | --- |
| 契约 C1-C3 | **Mac 裁决**：C1 照案批（+attestations-滞后态单列桩）；C2 改判=不加 flag、doctor 补 runtime_marker_version 字段；C3 照案批（跨域分工） |
| T1 四态探针 | **已实施（3051596，C1 裁决形）**：元数据门=tarball+attestations 双件套（att 滞后单列等待）；六场景桩自测 rc 0/0/0/1/2/1；att 门计数=2 实证真等 |
| T2 d1 断网仿真 | **已实施（a7b3559）**：景1 在册后断网→rc1+最后状态「在册」（不误判写未落）；景2 制品 404→①②分列诊断；本地全链绿 |
| T3 doctor 版本戳 | **已实施（b945572+按 C2 改判 d0a550b）**：runtime_marker_version 字段；缺口坐实过程入账（首版 flag 形被 C2 改判——本端实测既有面够用论成立） |
| T4 runtime 版本戳复核 | **已结（无缺口）**：marker-last 设计中断安全（rm→extract→marker 末写；中断解包现场由 d2②重解包收敛实证）；三链重萃取实证（0.1.29→30/31、0.1.33 重萃取窗）+同版本不重萃取（Mac 破案例）——结论：机制无缺口，零改动 |
| T5 d2 升级演练 | **已实施（54b940f）**：①同版本重装保留 ✓ ②残树自愈 ✓ ③跨版本腿条件自启（T8 后真链） |
| T6 UI 测试契约（Mac 跨域） | 首件已入（48af9f7 pools-f03.spec.ts，我复核通过 Linux 24/24 绿）；旧 pools.spec.ts 处置+stderr attach 待 owner 下轮 |
| T7 0.1.33 验收收口 | 见下记录 |
| T8 bump 0.1.34 | 进行中 |

## T7：0.1.33 验收收口记录（两轮证据+对账）

- 首轮（395837e）：product-e2e 2 红（b0 35e 掩码清单/c0 36h start --tray）+Playwright 24 红（nav-pools 超时）；
- 重跑：product-e2e 63/0/3 全绿——2 红定性环境 flake；Playwright 暖态单测=F03 断言 Expected true/Received false——**collapse 设计与 MP02 默认展开语义冲突**（spec 未随设计更新）；
- 冷启动机制钉死：persistent root /tmp/af-pw-root-0129（MP09 期建）+ensureRuntime 同版本不重萃取+首启重萃取窗——页面快照证 nav 在位=暖态正常；
- 处置：collapse 体验保留+首访默认展开（裁决②）；spec 修归 owner 同 PR（T6）；冷启动三件套两轴分工（Playwright fresh 轴=查看者态等价钉；persistent root 冷启动窗=z 域 d1/d2 仿真）。
- 对账：Release 元数据 sha=311a54ad1f41c59b6793b01cc37c595d41b56b5280b659d54598b5e00d320624（60,328,065B）与本地同树构建一致（元级闭环）；字节腿=主机网络拥塞双源超时（Release/npm 均 curl rc28），release-probe 后台长窗补跑中（probe 工具本身即本块 T1 交付——自举验证）。
- 2026-12-14 0.1.33 制品不可取活样本（Q13 四态分离设计的实域验证）：metadata+attestations+dist.integrity 在册（npm view）✓；dist.integrity=sha512-PO9bPPlT… 与本地双端已验构建**逐字同**（注册表声明字节=已验字节，内容密码学锁定）✓；tarball 传输自本主机 curl/npm pack 双路 60min+ 超时（rc28，主机网络拥塞）✗。判读：写已落账（integrity 锁定），仅本机传输路径故障——朴素「time 缺席=写未落可重发」判据在此样本会误判重发→409。四态分离+integrity 比对的探针设计由此样本验证。探针小病顺手修：curl -f 下 -w 码与失败回退拼接（"404curl-err"）——码与失败分开取。
- 2026-12-15 0.1.34 链收口：
  - #142 合入（fee640a，Mac 终评过+darwin 修复两件随评入线：$VAR 全角边界并集 10 站+d1 sed portable 形）；CI 两轮红各揪真缺陷（D3 七站自收+制品门 200 头≠制品可取）——门价值自证。
  - 双端对账：fee640a 树重建 sha=1103132505da66117d918a97c7b129a8fcd6792295509d6a14bb45dcfd160ef0（60,329,704B）与 Mac darwin 重建逐字同（确定性七连）。
  - tag v0.1.34（fee640a）+Release 传原件（资产字节数 API 精确核验；回读下载被网络截——旁路核验）；publish run 49340684712 success。
  - 三验 3/3（探针自证首演）：①元数据在册 ②制品 npm pack 路径 11031325… 逐字同（curl CDN 直链 404 持续 15min+——旁路核验）③装机 version/marker 0.1.34+doctor null（runtime_marker_version 生产首验）。
  - **CDN 直链滞后升级常态样本**：0.1.33 60min+/0.1.34 15min+（curl 直链 404 而 registry API/npm 路径始终可用）——探针 T1 后续增强建议：curl 404 时 npm pack 旁路自动 fallback；④判据 fresh-root marker 恒红（marker 首启才落）改 start-then-check 或 pending-extract 容忍（Mac 观察，收编 backlog）。
  - 0.1.33 字节腿同步闭合：npm pack sha=311a54ad… 对账（CDN 直链现象两版本互证）。
  - Q01 双机验收：darwin 装机 0.1.34+4 池 12 候选（rev23——d2 演练 seed 候选随真实升级保留=配置保真活证据）。
  - Mac 插曲全文补入（2026-12-15 inbox）：升级后老实例 launcher token 问题——0.1.34 装包后对 0.1.33 运行实例 stop 被拒（「无法核验实例归属（launcher.json 缺失或 token 不匹配，pid 63588）」）。机制=stop 前核验运行实例归属（token 比对），跨版本换代 token 不匹配=保护性拒绝防误杀（设计正确非缺陷）。处置=kill 63588→start 正常（PID 14070）。定性：设计内行为+升级 SOP 已知形态（同版本不触发、跨版本必触发）——已录 docs/runbooks/upgrade.md §2，不入缺陷账。
  - 排期余量：0.1.35=Q03 模型池与路由（#21 两契约先出证）、0.1.36=Q04 引擎状态、后续 Q05-Q14 按裁决版排期。

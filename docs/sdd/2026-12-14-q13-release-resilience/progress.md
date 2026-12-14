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

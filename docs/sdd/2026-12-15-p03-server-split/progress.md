# SDD ledger — plan: docs/sdd/2026-12-15-p03-server-split/plan.md

基点 main 7d541eb｜分支 feat/p03-server-domain-split｜主写 vince-pc（线 B）｜
draft PR 待开（认领板：本分支）。

## 状态

| 项 | 状态 |
| --- | --- |
| survey 符号测绘 | ✅（48 顶符/依赖单向/无回环/连续块边界——plan §1 已收编） |
| 计划 v1.2 | ✅ 落盘推送（7996eb9，rebase 8ded822）——**双批准收口**：Mac 终审 v1.1 ✅ + altasfabric-review 整体层 #154 通过 ✅（PS-1/2/3 吸收） |
| D1 裁决（拆分先行） | ✅ 收悉（经 altasfabric-review 转达）：拆分占一个 patch 位=0.1.37、双线 0.1.38 起步；排期文档对齐随整合 docs PR 落 |
| 评审回执处置 | PC-1 两态（回归 D2′ 原文，altasfabric-review 复核无异议，v1.3 报用户可否决）/PC-2 candidates 老化+手填行豁免（source 字段位）/PC-3 迁移标记/PC-4 A2 池半边记名首批/PC-5 fixture 工厂入 q37/Q37-1/2/3 随同 PR/G21 转 Mac——整合 docs PR（契约 v1.3+排期对齐+q37 计划）待落 |
| T1 parity harness | **✅ 完成（4d61224）**——selfproof 三判据全过（twin 同/探针红/还原同，70 PASS 行）；矩阵 34 格含 P03-PAR-409 A5 冻结+secrets 快照；bug 史如实入 ledger（R1 掩码/R2 作废/R3 假红/R4-R7 探针四修：staging 死树+首处替换不中发射点——执行副本=pkg vendor gateway（lib.cjs PYTHONPATH 语义）） |
| T2-T6 | 未开工 |

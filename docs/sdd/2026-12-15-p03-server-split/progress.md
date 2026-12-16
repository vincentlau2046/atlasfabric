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
| T2 注入骨架 | **✅ 完成（9c178a8）**——ServerDeps/CloudRuntimeState 类属性挂载（deps 12+cloud_rt 2+fn 7）；parity pre-T2 对拍 PASS+全量 1624（1 flake 重跑绿）；账本修正 _domain_revision=嵌套 fn |
| T3 cloud_handlers | **✅ 完成（1b44beb，rebase 028751c）**——869 行（mixin 20 方法+_SPEC_ATTRS+模块级 6 符号+5 常量）；改写=账本前缀化（self.deps/self.cloud_rt）；四重验证栈全绿（py_compile/AST 残留 0/全量 1624+0/parity PASS）；变换脚本 t3_extract.py 入档（装饰器行吞并+classattr 处置教训） |
| T4 pools_http | **✅ 完成（6d0cca4）**——1123 行（mixin 15 方法+_POOL_* 常量+盒）；**Responses 族 11 符号随域单源化**（plan 留守条款偏离：import 方向不变量强制，server 回流导入——Ruling 记录）；CHAT_COMPLETIONS/_ROUTE_READY_BUDGET_S/_profile_ingress_allows 单源化+回流；四门全绿（py_compile/残留 0/全量 1623+1 flake 重跑绿/parity PASS）；教训：启发式 import 表漏项→scope-aware 全扫描收口；锚点 replace 静默 no-op 三例（断言锚存在） |
| 挂账（非本块） | root package-lock.json 内嵌 @atlaswork/atlasfabric 版本停 0.1.34（0.1.35/36 bump 未同步第四镜像位）——0.1.37 bump 位须补（版本镜像纪律扩为四文件） |
| T5 | **✅ 完成（24fb794）**——symbols.md 定稿（三模块对照+#152 触点表+锚点同步清单+写者指派）；契约 v1.4 锚点同步（仅锚点零语义）；**分树 product-e2e 全量 PASS 71/0/3 exit 0** |
| T6 | **✅ 完成于独立小 PR #156**（feat/t6-gate-domain-lists，f1125d0）——收编钉 34/34 PASS+活体双开放行；§7+脚本同 PR 同步 |

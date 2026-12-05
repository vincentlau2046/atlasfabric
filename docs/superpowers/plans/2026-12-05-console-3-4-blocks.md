# 0.1.5 ③-4 剩余能力块 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (inline, per standing overnight mandate 2026-12-05). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 0.1.5 发布：③-4 四块（云端管理 / 安全深化 / 能力包 / 向导）在 AF 网关 + 新壳控制台落地，替换壳内建设中占位；先落已裁决的 publish.yml 复核退避。

**Architecture:** AF 网关（stdlib-only, CAS JSON 配置域 + schema_version 逐域版本戳）新增各块端点；console 新壳把已移植未接线的 IF 面板重接到 AF-native 客户端与端点；e2e 脚本逐块延长步骤。语义以 IF v7.12.47 行为为对照基线（移植语义，不复制代码）。

**Tech Stack:** Python 3.11 stdlib gateway / TS + no-build console / bash e2e。

**Spec:** docs/architecture/atlasfabric-0.1.1-product-delivery.md（:96-104 0.1.5 范围）+ docs/architecture/slot-12-config.md（迁移白名单 / 鉴权决策表 / S4 版本戳）+ 调研报告（2026-12-05，Explore 代理面上扫描）。

## Global Constraints

- 一切经 PR；main 直推禁止；conventional commits；commit 尾 `Co-Authored-By: Claude Code <noreply@anthropic.com>`；PR 尾 🤖 Generated with [Claude Code](https://claude.com/claude-code)。
- `@atlaswork/*` 0.1.x 只升 patch；本轮 0.1.4 → 0.1.5（版本位 + CHANGELOG 只在最后一个块 PR / 发布 PR 动）。
- 网关 stdlib-only；CAS `expected_revision` → 409 `revision_conflict`；校验失败 → 400 `invalid_config`；新配置域必带 `schema_version`（slot-12 S4）与旧版/未知字段/未来版本/失败不落盘四类用例。
- `base_url` 存储不带 `/v1`（转发自拼）；空 keys 列表 = 全 401（既有语义不回退）。
- 配置/敏感文件权限位：config 0644、secrets/keys 相关 0600；脱敏红线（密钥不打印、不进日志/测试 fixture 用合成值）。
- e2e 隔离 HOME/prefix/root，假凭据，独立端口段；制品脱敏扫描维持。
- token 红线；不碰 IF 生产树与 :8999。

## Round Ruling（2026-12-05，托管裁定）

1. **块序**：P0 publish 退避（已裁决 adjudication Task 3，独立小 PR）→ P1 云端 → P2 安全深化 → P3 能力包 → P4 向导 + 版本位/CHANGELOG → 发布（tag + publish.yml + registry 三重复核 + 双端 e2e @ 合并提交制品）。
2. **块计划即时成文**（Ruling）：四块的 ported 面板/客户端已在仓内但未通读；为避免基于未读代码写出虚构接口，每块开工时先派 fresh-context 设计摘要代理（读 ported 面板 + IF 对应实现 + AF 现状），我据其写该块的详细任务节（本文件追加），再 TDD 实施。代价：计划文件非一次性完整；收益：每节接口真实。
3. **adjudication Task 2 已核实在位**（cssIntegrity.test.ts 存在，套件 529 绿，console 0.1.15）——只需在其 ledger 补完成线，不再开 PR。
4. **anomaly 次级区**（壳内仍挂 ③-3 占位文案）：在 P1 console 接线时一并核对异常数据现有出口，裁定去留（数据域 ③-3 已交付，属菜单卫生，不算新能力块）。

---

## Task P0: publish.yml registry 复核指数退避（adjudication Task 3）

**Files:**
- Modify: `.github/workflows/publish.yml`（recheck 步骤 :56-64 区域）
- Ledger: `.superpowers/sdd/adjudication-2026-12-05/progress.md`（补 Task 2 完成线 + 本任务线）

**Interfaces:**
- Consumes: 已裁决参数 15/30/60/120/240s（累计 ≈7.75min），fail-closed exit 1 不变；10×30s 已否决。
- Produces: 下次发布 run recheck 窗口覆盖 ~5min 传播 + 尾部余量。

- [ ] **Step 1: 改 recheck 循环为 5 次退避（15/30/60/120/240）**
- [ ] **Step 2: actionlint / yamllint 或 `gh workflow view` 校验语法**（无本地 lint 则 `python3 -c yaml.safe_load`）
- [ ] **Step 3: 分支 `ci/publish-registry-backoff` → PR → 合并**（CI-only：无版本位、无 CHANGELOG）
- [ ] **Step 4: adjudication ledger 补记 Task 2（在位证据）+ Task 3（merge sha）**

## Task P1: 云端能力块（设计节于开工时按 Ruling 2 追加）

_待块开工时成文：网关 cloud 配置域 + 端点 + console CloudPanel 接线 + e2e 步骤。_

## Task P2: 安全深化块（同上待成文）

## Task P3: 能力包块（同上待成文）

## Task P4: 向导块 + 0.1.5 版本位 + CHANGELOG（同上待成文）

## Review Focus（全轮）

- 密钥形态：任何新端点/日志/测试不得落真实密钥；响应脱敏沿用 _known_secrets（新配置域的 secrets 必须纳入脱敏集）。
- CAS 竞态：新配置域并发写必须 409 而非后写胜；失败不落盘。
- 权限位：secrets/keys 新文件 0600；打包白名单禁入用户配置。
- 空态语义：empty 列表语义与 IF 对照（如空 keys=全 401、空 providers=无云路由）——不得静默放行。
- e2e 新步骤必须可重复（幂等）且隔离（临时 HOME/端口）。

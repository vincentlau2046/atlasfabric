# progress — v0.1.40 云端+路由收口（feat/cloud-routing-closure → PR #168）

owner: vince-pc / Atlasfabric-F4（routing 域线 B）
base: 3332375（origin/main，#167 Q38 合入点）
plan: docs/sdd/2026-12-17-v0140-cloud-routing-closure/plan.md

| # | 任务 | 状态 | 提交/证据 |
|---|---|---|---|
| T0 | 台账刷新三件（排期 v3 / baseline 校准表 / limitations 窗口注记+#7 处置行） | 完成 | a2bfb2b |
| T1 | 后端 #7：池面 OAuth 429 → 账号冷却（`_pf_oauth_acct` 捕获 + `OAuthLedger.note_429` 记 Retry-After；Pool429OAuthNonLinkageTest 翻转 R-O4-1 联动语义 RED→GREEN，目标 130 例绿） | 完成 | fd14e10 |
| T2 | 后端直发单锁快照 `_snapshot_routing_state()`（单 `_ADMIN_WRITE_LOCK` 事务取 engines/cloud/upstreams；栈过滤仪器钉 test_direct_snapshot.py，排除 `_known_secrets` 洗名读；RED→GREEN 29 例含 s5b/q38 复跑） | 完成 | 337c925 |
| T3 | console OAuth Device Flow 轮询闭环（FlowPhase 状态机 done/expired/gone/error 分支+卸载清理+代际序号；fake-timers 脚本化钉 4 例）+ 两击式解绑 | 完成 | 2cf19f3 |
| T4 | console 四入口接线：解绑 DELETE /admin/oauth/\<id\>、删源 DELETE /admin/cloud/providers（两击式）、别名行内编辑（最新指纹 CAS+409 复核）、配额刷新 POST /admin/quota/refresh | 完成 | 2cf19f3 |
| T5 | console 面板重构：左列表状态灯+认证徽章、余量探针/配额摘要结构化（百分比条弃 JSON dump）、两步式添加抽屉、导航 模型池→路由池组；版本戳同源（vite `__APP_VERSION__` 源切 packages/product/package.json，Shell 测试钉同源断言） | 完成 | 2cf19f3 |
| T6 | bump 0.1.40 四版本位+双 CHANGELOG；验证 gateway 全量+console vitest(749)+tsc；→ 发布链（候选构建→双端 SHA→tag→Release→publish.yml→probe） | 完成（发布链待用户合入后） | （本提交） |

## 验证回执

- gateway 全量：**1687 passed, 1 skipped, 111 subtests passed**（EXIT=0，626.69s）。
- console：`npx vitest run` 81 文件 749 例全绿（EXIT=0）；`npx tsc --noEmit` 零错（EXIT=0）。
- e2e：**48 passed（8 project = 2 主题 × 4 视口 × 6 用例，5.0s）**——worktree 0.1.40
  网关 + 现构建 dist（版本戳 0.1.40 在、0.1.34 无实证）；首跑失败根因=9175 被
  12-14 陈旧 0.1.33 网关占座（reuseExistingServer 静默复用）+ fresh worktree 无
  vendor runtime（ATLASFABRIC_PYTHON dev 桥解），非本块回归。

## 跨域协调回执

- T1 `cloud_handlers.py` 披露 ping 已发（§8 收端 inbox）。
- **Mac 跨域会签已回**（2026-12-17T02:52Z，PR#168 评论 7793299614）：域让渡同意，
  条件核验——①冷却态入 RuntimeView 注入族不入 provider_fingerprint：
  满足（`AccountCooldownLedger` 纯内存 quota.py:67，deps 注入
  server.py:385→`select_account(ledger=)` 注入参消费 cloud_handlers.py:241，
  零 cloud.json 写、零指纹触碰）；②cred_gen 语义照旧：满足（T1 只触池 429
  分支，与直路 O4 S3 同写口）；③锁纪律遵 #165 后形态：满足（note_429 内建
  threading.Lock，调用点在管理写锁外、零进程 spawn）。
- 3b 函数级互斥预告收悉（#168 触 oauth 区，3b 触 provider-models/CAS/声明
  写口区；合入序 3b rebase）。
- #167（Q38）Mac hunk 抽查：主体通过；Q38-7 转 follow-up 挂账（已落排期
  0.1.41 行，(b) 重释路径标注用户裁决面）。
- server.py 直发快照 file-touch 已在 PR #168 正文披露。

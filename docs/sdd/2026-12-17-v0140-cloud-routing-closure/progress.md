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
- e2e：发布门前跑（4 视口×双主题）。

## 跨域协调回执

- T1 `cloud_handlers.py` 披露 ping 已发（§8 收端 inbox；Mac 会签/rebase-only 待回）。
- #167（Q38）Mac hunk 评审：用户明示先合（评审落 main 续）。
- server.py 直发快照 file-touch 已在 PR #168 正文披露。

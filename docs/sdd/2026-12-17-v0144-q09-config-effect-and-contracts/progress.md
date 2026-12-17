# progress — v0.1.44 Q09 配置生效闭环+契约源+floor 收口（PR #172）

owner: vince-pc / Atlasfabric-F4（线 B，工作单 39cc）
base: 8b40fab（origin/main = v0.1.43 发布点）
plan: docs/sdd/2026-12-17-v0144-q09-config-effect-and-contracts/plan.md

| # | 任务 | 状态 | 提交/证据 |
|---|---|---|---|
| plan | plan.md 落盘（审视表+设计+TDD 序） | 完成 | 58252de |
| T2a | 脱敏导出/diff/快照 CAS 恢复（config_snapshots.py + server.py 4 路由+5 钩位点；6 测试） | 完成 | 8165fbe |
| 安全 | 恢复名严格语法整匹配先于路径拼接（auto review HIGH：snap-../../ 穿越形可越 last-good 读任意 json 回写 config 域）+穿越钉 6 例 | 完成 | 7743d26 |
| T3 | AF 原生域契约单一事实源（21 端点）+防漏登钉（提取⇄登载双向+方法列同钉）+baseline A02 关闭 | 完成 | 2cfae87 |
| T4 | floor_models disabled_models（零行为差钉+写口 disable/enable/remove/add+投影）+CloudWorkbench 声明面解锁 | 完成 | 361e225（gateway 8 测试；test_cloud_http 63 全绿） |
| 脆断 | q38 记账行读后写窗口轮询（满载两例实发：rows==[] 非逻辑错） | 完成 | 0a97394 |
| T0 | CloudWorkbench 三高优回归修复（工单 39cc 增补）：label 误触/discover 真实化+candidates 渲染/VL 三态回补（3 回归单测+2 存量钉随改判） | 完成 | e080268（console 366+tsc 0+build） |
| T1 | 六态状态机+DOMAIN_EFFECT+草稿守卫三动作+SettingsWorkbench 备份恢复卡（导出/差异/快照 CAS 恢复） | 完成 | ed4d247（新增 9 测试；console 376+tsc 0+build） |
| T5 | 台账（schedule 0.1.43 已发/0.1.44 本块、known-limitations #3 收口行、baseline A02 关闭随 T3）+bump 0.1.44+CHANGELOG+progress | 完成 | 本提交 |
| 终验 | gateway 全量+console 全量 | 见验证回执 | — |

## 验证回执

- gateway：终版全量 **1723 passed, 1 skipped**（0.1.44 终版，653.58s；含快照钩子
  响应序修复 5f56081）。定向：test_config_snapshots 7 / test_af_native_contract 4 /
  test_cloud_disabled_models 8 / test_cloud_http 63 / test_q38_responses_direct 13 全绿。
- console：vitest **43 文件 376 passed** + tsc 0 错 + vite build 绿（终版）。
- e2e：**48 passed**（8-project，worktree 网关+0.1.44 构建件）。首轮 48 全挂
  实为环境坑：fresh worktree 缺 `packages/product/console/index.html`（bin
  consoleIndexPath vendor 面，gitignore）→ `GET /` 404、/api/status 探活 200
  照常（reuseExistingServer 无从报错）——cp console/dist 即修（网关每请求读
  文件，免重启）；坑已录 memory console-e2e-env-pitfalls（两坑→三坑）。
- 遗留脆断修复实发：满载套件 q38 row_direction 两例（1708 passed 大盘）根因=
  记账行落库收口于响应回流后的读后写窗口——`_last_request_row` 改轮询 ≤2s，
  断言强度不减。

## 安全评审回执（auto review）

- restore_snapshot 路径拼接先于校验（startswith 前缀允许 snap-../../ 穿越）→
  `_SNAP_NAME_RE` 严格语法 fullmatch 先行 + is_symlink/父目录锚定双重锚；
  list/prune 过滤同语法收紧；穿越形拒绝钉 6 例（7743d26）。

## 跨域声明回执

- T4 cloud.py/cloud_handlers.py：Mac 3b/3c/3d file-touch 预告回执=**无在飞照准**
  （inbox 2026-12-17T09:43:34Z）；落码 keep 函数边界（provider-models handler
  mutate 函数内 disable/enable/add/remove 四分支——3b rebase 合序预告遵照）；
  disabled_models 为 provider 级字段，与 3a price_cache_hit（_SPEC_ATTRS 模型级）
  分属无冲突（Mac 同回执确认）。
- 双标签页草稿守卫不复制网关 CAS 语义——冲突判定纯客户端（版本轮询），写口
  仍走既有 CAS 提交面。
- 快照/导出/恢复零明文红线：快照不含 secrets（R-O4-7），keys 恢复=声明面+
  重签注记；导出 keys/secrets 只出指纹（零明文门禁钉在 test_config_snapshots）。

## 回退

- T2a/T3/T4/T1/T0 独立 commit 单独 revert；快照目录删除即净；
  disabled_models 向后兼容（回退后存量字段被忽略=行为回 0.1.43）。

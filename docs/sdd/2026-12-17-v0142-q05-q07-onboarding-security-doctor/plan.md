# plan — v0.1.42 Q05–Q07 首次接入/访问保护/自助诊断（feat/v0142-onboarding-security-doctor）

主写：vince-pc（用户工作单 39cc 指派本块；排期台账原标线 A=Mac——改派随本 PR 与
§8 收端 inbox 披露，Mac 不重复开工）。基点：origin/main = d3a60e8（v0.1.41 发布点）。

## 0. 用户契约要点

T1 Q05 首次接入与空态引导（F08 收口 + start tray 提示；实测 ≤3 分钟从进控制台到
首次成功请求）；T2 Q06 访问保护重构（F06 收口：矛盾徽章→单一状态；全生命周期验证）
+ known-limitations #8 重审落盘；T3 Q07 自助诊断（只读 /admin/diagnostics 7 域+
cmdDoctor 合并+控制台诊断卡+故障注入验收）；T4 台账同步+bump 0.1.42。

## 1. 迁前审视（migration-review §1 摘要）

**基线与范围**：基点 d3a60e8 已合代码；边界一句话=新用户首跑引导、保护态呈现重构、
只读诊断面新增。输入=既有命令输出/查询面；输出=start JSON 增键、/admin/diagnostics
新端点、三工作台呈现改造；状态写入者=**零新增**（诊断端点只读零副作用；保护策略
写口沿用既有 /admin/keys policy 面）；必须保留的失败行为=鉴权门禁语义不变（F06
只改呈现与文案）、ops reconcile/reset 行为不变（只做呈现隔离）。

| 清单 ID | 证据 | 处置 | 理由/影响 |
|---|---|---|---|
| F06（quality plan:32） | SettingsWorkbench.tsx:89-90 未初始化+已拦截并列 | **纳入**（Q06） | 单一状态卡三分支；按钮文案改口；门禁语义零变更 |
| F08（quality plan:34） | PoolsWorkbench 空态只提示 API/导入 | **纳入**（Q05） | 有模型=快建首池；无模型=三入口 |
| #8（limitations §8） | oauth.py revoke_account:667 尽力而为+删档 | **复核落盘**（0.1.42 重审窗口） | 代码实证复核；结论写回 limitations #8 |
| A01–A12 | 全表 | 无交集 | 本块零迁移零配置写路径；诊断读面消费既有读口 |
| 新发现问题 | start JSON 无 tray 字段（用户无从知晓缺省托盘/退出方式） | **纳入**（T1） | 增键兼容既有键（additive） |

**停止条件检查**：所有权=bin/console/server.py 本端（Mac 3b/3c/3d 云域文件零触碰；
诊断对 cloud 元数据只读消费走既有读口——R3-② 惯例）；对外契约=start JSON additive
增键、新端点 additive；冻结路径/生产数据=不触；回退=单 commit 可 revert。

## 2. 设计

### T1 Q05 首次接入
- `bin/atlasfabric.cjs` cmdStart 成功输出 JSON 增 `tray: args.tray !== false`
  （缺省 true；additive 兼容既有 console_url/api_url/pid/root/port）+ 用法行/注释
  明示「缺省随启托盘，--no-tray 退出」。钉：bin 测试（spawn/lib 套件既有形态）。
- `StatusWorkbench.tsx`：`首次接入引导卡`（data-testid=onboarding-card）——展示条件=
  无已启用云端 provider && 无本地引擎模型 && 无池（三个既有查询空态合成）；
  三入口：云端接入（hash `#/cloud`）/本地推理（`#/local`）/导入配置（`#/settings`
  + ImportCard 展开参数）；`[跳过]` 置 localStorage dismiss（af-onboarding-dismissed，
  per-viewer 便利性存储）。
- `PoolsWorkbench.tsx`（F08）：空池态分支——目录有模型 →
  「从已配置模型快速创建首池」按钮（预填全部已配置模型建首池，走既有建池写口）；
  无模型 → 云端/本地/导入三入口直达。
- 实测记录：progress.md 落「环境（机型/网络）+计时」——有可用 API Key 新用户从
  进入控制台到首次成功请求 ≤3 分钟；日常启动零新增确认步骤。

### T2 Q06 访问保护（F06）
- `SettingsWorkbench.tsx` 鉴权卡重构：
  - 三态单徽章（data-testid=settings-protection-status）：
    ①`本机免密调用中`（policy off 或未启用且无强制）；
    ②`已启用 API 密钥保护（N 把有效密钥）`（enforced && active && keys>0）；
    ③`密钥保护已开启 · 暂无有效密钥`（enforced && keys==0——warn 色提示即将
    全拦）。「未初始化」并入 ①/③ detail 行不再并列矛盾。
  - 按钮：`启用 API 密钥保护`（原「开启鉴权」）/`允许本机免密调用`（原「关闭新
    策略」）。语义零变更（同写口）。
- 全生命周期验证（测试钉）：
  - 首次签发明文一次性回显（既有 settings-key-reveal）；
  - 一键填入试验台/观测会话（既有 fillBench→内存会话）；
  - 刷新页面清空：组件重挂载后 issued=null（React state 即清）；
  - **不落 localStorage/日志/磁盘**：钉测试断言 localStorage 无 key 明文；
    网关侧审计（_record 无凭据列、anomalies 只元数据——既有纪律，文档引用）；
  - 吊销最后一把强提示：keys.length===1 时 confirm 文案升级（「这是最后一把有效
    密钥，吊销后本机调用将被拦截」）；
  - 过期/恢复保护：策略过期恢复路径复核（admin/keys policy 现行为）+ limitations
    #8 复核结论落盘（revoke 竞态窄窗口维持「保留+缓解有效」或按复核证据修订）。

### T3 Q07 自助诊断
- `GET /admin/diagnostics`（server.py do_GET admin 区，`_guard_local` 门 +
  `Cache-Control: no-store` + 零副作用纯读）：7 域结构
  `{"generated_at", "domains": {runtime|gateway|config_refs|engines|cloud|storage|tray}}`，
  每域 `{ok, items:[{check, ok, detail, next_step?}]}`；next_step 仅异常项携带，
  值含可操作指引（含控制台路由提示形如 `#/settings`）：
  ①runtime（python source/marker version/版本一致性）②gateway（lock 持有/pid 活/
  端口占用）③config_refs（cloud.json/pools 解析 + 池候选悬空引用：provider/profile
  不存在清单）④engines（引擎态+硬件资源摘要——/api/engines 既有读投影复用）
  ⑤cloud（provider 数/OAuth 账号掩码计数/冷却中账号数——掩码纪律零 token）⑥storage
  （data/ 关键文件在位 + .integrity.json 读出与新鲜度）⑦tray（托盘伴侣自检状态）。
- `cmdDoctor`：lock 持有者存活时 `GET /admin/diagnostics` 只读合并进输出
  （`gateway_diagnostics` 键；读失败降级 `gateway_diagnostics_error`，离线探测保留）。
- `SettingsWorkbench.tsx`：「自助诊断」只读状态卡（逐域 ok/items/next_step）+
  `[重新检查]`（refetch）+ next_step 可点击（路由提示跳转）；reconcile/reset 写
  操作移入「手动维护」折叠区（`<details>`），与诊断卡显式分离。
- 故障注入验收（脚本/测试三场景）：端口占用（预占 9200 起服）、池配置悬空引用
  （候选指向不存在 provider）、运行时缺失（破坏 runtime 目录）——doctor 与控制台
  均给出一致 next_step；全程零用户数据写入（断言 data/ 快照不变）。

### T4 台账
- schedule：0.1.41 标已发（d3a60e8+发布链回执）；0.1.42 标本块（本 PR）。
- `docs/sdd/2026-12-13-product-quality/progress.md`：Q05–Q07 状态更新（F06/F08
  收口引用）。
- known-limitations #8：重审结论落盘。

## 3. 测试计划（受影响文件）

- bin：`spawn.test.cjs`/`lib.test.cjs` 增 start JSON tray 键钉 + doctor 合并钉
  （网关在跑/不在跑两态）。
- gateway：新 `tests/test_diagnostics.py`（7 域结构/_guard_local/no-store/零副作用
  快照/悬空引用/故障注入三场景）；server 既有套件回归。
- console：`SettingsWorkbench.test.tsx`（三态徽章/按钮文案/生命周期五点/最后一把
  强提示）、`StatusWorkbench.test.tsx`（引导卡条件/跳过）、`PoolsWorkbench.test.tsx`
  （F08 两分支快建首池）、诊断卡测试。
- 全量：pytest + vitest/tsc/build + Playwright e2e + bin 测试。

## 4. 实施序（TDD）

| # | 任务 | 依赖 |
|---|---|---|
| T1a | bin cmdStart tray 键（RED→GREEN，bin 测试） | — |
| T1b | StatusWorkbench 引导卡 + PoolsWorkbench F08（RED→GREEN） | — |
| T2 | SettingsWorkbench 三态重构+生命周期钉+最后一把强提示+limitations #8 落盘 | — |
| T3a | /admin/diagnostics 端点（RED→GREEN：结构/门/零副作用/悬空引用/注入三场景） | — |
| T3b | cmdDoctor 合并 + 控制台诊断卡（RED→GREEN） | T3a |
| T4 | 台账同步 + bump 0.1.42 + 全量（pytest/vitest/tsc/build/e2e/bin）→ 发布链 | T1-T3 |

**设计状态**：草案（按工作单契约转写）｜裁决 2026-12-17（工作单 39cc）｜保留项：
鉴权门禁语义、ops 行为、revoke 竞态处置现行（复核后落盘）｜必验平台：Linux 全量
+CI 门（darwin 随 Mac 抽查/会签）｜回退：单 commit revert｜负责端：vince-pc。

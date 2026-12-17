# plan — v0.1.44 Q09 配置生效闭环+AF 原生契约源+floor/model_specs 收口（PR #172）

主写：vince-pc（线 B，工作单 39cc）。基点：origin/main = 8b40fab（v0.1.43 发布点）。
跨域：T4 涉 cloud.py（声明读侧可选字段）+ cloud_handlers.py provider-models 写口区
（=Mac 3b 预告区）——file-touch 预告已发（§8 收端 inbox），等 3b 在飞状态回执；
无在飞即实施（合入序 3b rebase，#168 先例）。floor_models 实位=config_diff.py? 实为
**cloud.py:151**（config_diff.py:151 是 diff_export——工作单笔误已核）。

## 1. 迁前审视（migration-review §1 摘要）

**基线与范围**：基点 8b40fab；边界一句话=配置改动从「写了」到「知道生效到哪一步」
（六态呈现+草稿保护+预览）+ 脱敏导出/差异/快照恢复 + AF 原生端点契约源单列 +
spec 模型可停用。输入=effect matrix/既有 CAS 写口/config_diff 既有纯函数；输出=
新只读端点×3+恢复端点×1+滚动快照钩子+控制台六态组件/冲突流+契约文档+测试；
状态写入者=**新增 root/backups/last-good/ 滚动快照（管理面提交成功钩子）**——
唯一新写路径，落在产品可写根内（A07 合规）。

| 清单 ID | 证据 | 处置 | 理由 |
|---|---|---|---|
| A02 | AF 原生端点无契约源（IF openapi 只盖 IF 面） | **纳入**（T3） | af-native-api-contract.md 单一事实源+防漏登钉 |
| #3（limitations） | cloud.py floor_models 恒含 specs 键；spec 模型不可停用 | **纳入**（T4） | disabled_models 向后兼容可选字段；存量零行为差 |
| F05 系列 | effect matrix 已立但控制台无六态呈现 | **纳入**（T1） | 统一状态组件锚定矩阵语义 |
| A07 | 新写路径 last-good 快照 | **合规设计**：产品可写根内、0700 目录、滚动 5 份、非 secrets（keys 明文不复制——恢复语义注记见 §2） | slot-12 同则 |
| A09/A11/其余 | — | 无交集（A09 已于 0.1.43 收口呈现面） | — |

**停止条件检查**：对外契约=additive（新端点/新可选字段 disabled_models）；冻结路径
=不触 IF 侧；回退=T1-T4 独立 commit 可单独 revert；快照回退=删目录即净。

## 2. 设计

### T1 配置生效六态 + 双标签页草稿保护 + 变更预览（console）
- 统一状态组件 `ConfigStateBadge`（console/src/lib/configEffectState.ts 纯状态机
  +组件）：六态=未保存(localDirty)/冲突(远端 version 变化∩本地草稿)/待重启或待
  重部署(域∈{health,engines}——matrix 生效时点映射)/已生效（热生效域提交成功）/
  失败(提交错误)/已回滚(409 回滚回执)。域→生效时点映射=matrix 表硬编码常量
  （锚定 matrix 文档，函数名引用）。
- configSync.ts 升级：轮询 config_version 变化 ∧ 本地未保存草稿 → 冲突态；三动作
  `[对比差异]`（POST /admin/config/diff 草稿脱敏形 vs 最新导出）/`[保留草稿重刷
  基线]`（本地基线更新为最新 version，草稿保留）/`[放弃草稿加载最新]`。草稿
  **绝不静默覆盖**（钉）。
- 提交前脱敏预览：组合提交面前置 diff 预览（新增/修改/删除+本域生效方式标注）。

### T2 脱敏导出/差异/快照恢复（gateway）
- `GET /admin/config/export`：复用 `config_diff.redacted_export(root)`（只读，
  _guard_local+no-store）。
- `POST /admin/config/diff`：body `{local, other}`（两份脱敏导出形）→
  `config_diff.diff_export(local, other)` 行数组（纯函数面，服务端不落盘）。
- 快照钩子：管理面配置提交成功路径（PUT /admin/config 组合提交+单域 PUT 成功
  后）调 `snapshot_last_good(root)`——滚动 `root/backups/last-good/snap-<ts>/`
  存 config/*.json（**非 secrets**——R-O4-7 同则：明文凭据不复制；keys 恢复
  语义=声明面恢复+明文重签注记）+ .integrity.json 基线；保留最近 5 份。
- `GET /admin/config/snapshots`（列表：名/ts/域 revision 摘要）；
  `POST /admin/config/restore`（body `{snapshot, expected: {域: revision}}`——
  CAS 预检 current revisions 与 expected 一致才落盘（复用既有域写校验）；
  成功后重建 .integrity.json 基线；零明文涉及）。
- SettingsWorkbench：导出下载按钮+文件差异预览（上传对端导出→diff 行呈现）+
  快照历史列表+恢复（二次确认）。

### T3 AF 原生域契约源（A02 收口）
- `docs/architecture/af-native-api-contract.md`：AF 原生端点单一事实源——
  /admin/pools*、/admin/diagnostics、/admin/oauth/*、/admin/quota*、
  /admin/config/*、/api/metrics/daily、/api/metrics/providers（逐端点：方法/
  门/语义一句+指向实现函数）。IF 冻结快照（api-spec/openapi.yaml）不动。
- `test_af_native_contract.py`：源码路由字面提取（do_GET/do_POST 分派串）对
  契约文档登载集比对——AF 原生族新增端点未登载即红（防漏登）。
- migration-baseline A02 行关闭。

### T0 CloudWorkbench 三高优回归修复（工单 39cc 增补，实施中用户下达）
- label 误触：模型卡外层 `<label>` → `<div>`，label 只包 checkbox+模型名
  （别名/能力控件移出——点「别名✎」不再触发 checkbox onChange 致 user-added
  模型被取消勾选并从并集消失）；
- 刷新远端目录：按钮接真实 `cloudDiscover`（POST /admin/cloud/discover，
  loading+结果/报错提示，完成后 invalidate）；模型集并入 `provider.candidates`
  （未勾选候选渲染为可勾选卡）；
- VL 能力打标回补：每卡 `supports_vision` 三态（未声明→true→false→清除 null），
  写口 provider-models `tag`；与 T4 disabled_models 兼容（打标不改勾选语义）；
- 回归单测：别名点击零 provider-models POST / discover 真实 POST+candidates
  未勾选渲染 / VL tag 带 supports_vision；存量 discover 用作「无副作用刷新
  触发器」的两处钉随改判更新（旧钉「零 POST」即回归本体）。

### T4 floor/model_specs 可停用（#3 收口）
- cloud.py `floor_models(rec)`：`=(enabled_models ∪ model_specs 键) \ disabled_models`
  （disabled_models 缺省/空 → 行为 100% 不变；顺序去重保留）。
- cloud_handlers provider-models：`disable` 对 model_specs 键 → 写入
  `disabled_models`（user-added 维持现状仅移出 enabled_models）；`enable` →
  从 disabled_models 移出（+既有 enabled_models 加回）。发布（servable）/
  直路由/入池全走 floor_models 消费点 → 停用自动退出（零额外改动）。
- CloudWorkbench：解除 specBacked 强锁定（勾选/停用控件全域可用）；spec 模型
  保留「声明面」徽章；fixture/类型补 disabled_models。
- 测试：存量无字段零行为差钉 + spec 停用→floor 不含→恢复→floor 含 +
  provider-models disable/enable 写口钉 + 前端启停钉。

## 3. 实施序（TDD）

| # | 任务 | 依赖 |
|---|---|---|
| T2a | export/diff/snapshots/restore 四端点+快照钩子（RED→GREEN：脱敏零明文门禁/CAS/CAS 恢复/滚动 5） | — |
| T3 | 契约文档+防漏登钉+A02 关闭 | — |
| T4 | floor_models disabled_models+写口+前端解锁（RED→GREEN：存量零差/停用恢复同步退出） | — |
| T1 | 六态组件+configSync 冲突流+预览+Settings 接入（RED→GREEN：草稿不静默覆盖/三动作） | T2a（diff 端点） |
| T5 | 台账（0.1.43 已发/0.1.44 本块/Q09 行）+bump 0.1.44+全量门禁 | T1-T4 |

## 4. 验收与回退

- 必过：双标签页草稿保护/重启回读恢复快照/脱敏导出零明文门禁/model_specs
  停用恢复/A02 契约覆盖；全量 gateway pytest+console vitest/tsc/build+e2e+bin。
- 回退：T2a/T3/T4/T1 独立 commit 单独 revert；快照目录删除即净；disabled_models
  字段向后兼容（回退后存量字段被忽略=行为回到 0.1.43）。
- 跨域：T4 实施前等 Mac 3b 在飞回执（预告已发）；darwin 面随 Mac 抽查。

**设计状态**：草案（工作单 39cc 转写）｜裁决 2026-12-17｜保留项：IF 冻结快照/
keys 明文不复制（恢复=声明面+重签注记）｜必验平台：Linux 全量+CI｜回退：见上｜
负责端：vince-pc。

# W3 实施方案 · 配置与操作（FR-23 / AC-23 / T-23）

[总纲](plan.md) · [阶段四](phase-4.md#w3) · [进度](progress.md) · 分支 `console-actions` · 版本位 0.1.63（排期以台账为准；release-plan.md 表内版本号为规划初值不回改）

## 迁前审视（按 migration-review.md 逐项对照）

- **迁移面盘点**：本包为 SDD 阶段四 W3 规划内件，无新增 IF 迁移面——复用既有提交接口与冲突回执（config 写入域 = `config_handlers.py`/`engine_handlers.py`/`cloud.py` 既有端点族，零新端点）。**gateway 零改动（D2 不适用：无 schema 变更、无存储面触碰）**。
- **纳入**：五态独立反馈（保存/生效/失败/冲突/恢复）、提交前目标与影响范围确认、保存中禁重复提交、冲突保留非敏感草稿并重载差异、离开脏表单可取消、网络中断先查真态——全部为 phase-4.md W3 设计段列举项，逐项落。
- **保留**：SettingsWorkbench 的 U3 版本确认+事务续查+T1 双标签页守卫+CAS 409 三动作裁决（0.1.44 q09 落地件）**原样保留为冲突面权威实现**，本包不重做只对齐消费；S7h LocalWorkbench 草稿 CAS 纪律保留；S7i CloudWorkbench per-preset 凭据键控保留（凭据独立态纪律不放松）。
- **延期**：涉及 S3 的导入入口归阶段五（phase-4.md 明文），本包不做。
- **不适用**：D2（无库变更）；URL 面不扩（W1 face 白名单不新增写入键——密码/凭据/草稿不入 URL 红线续守）。
- **红线核对**：D3 默认真实调用为零（不新增任何默认「试调用」面）；D1 目标变化重确认（保存目标变更时确认行重出）；AC-23 窄视口可达+无横向溢出。

## 现状盘点（对码基线 c9f6ea3）

| 工作台 | 已有 | 缺口（W3 补） |
| --- | --- | --- |
| SettingsWorkbench | T1 版本轮询守卫+CAS 409 逐域回执+三动作裁决（草稿绝不静默覆盖）+事务续查 | 「保存→生效核对」二次确认行（config_version 轮询到位后回填）；确认行目标/影响范围 |
| LocalWorkbench | 草稿 CAS（engineId+revision）、saveNote 单行反馈 | 进程状态 vs 期望配置**双卡分离**；生效态徽章（已生效/待生效/未运行）；双击去重；冲突三动作对齐 Settings 语义 |
| CloudWorkbench | per-preset 凭据键控、OAuth 掩码、两步表单 | 凭据仅显示**设置状态**（已设置/未设置/掩码，不冒充已验证）；双击去重；目标/影响确认行（凭据掩码不回显）；冲突对齐 |

## 设计

### 1. 共享件：`shell/useSaveGuard.ts`（console 内共享 hook，不入 ui-kit）

三能力，供三工作台同构消费：

1. **in-flight 去重**：`guard.inFlight` 期间保存键禁用+提交函数短路——AC-23「双击仅一次写请求」的行为钉（Vitest：双击→恰 1 次 POST，三工作台各一例）。
2. **冲突回执分派**：409 → `guard.conflict` 态——非敏感草稿保留（凭据/密码/token 类字段**清空**，白名单外字段全保留）+重载远端差异呈现+三动作（以我为准=携带新 expected 重提交 CAS / 以远端为准=弃草稿 / 手并=逐域呈现）。Settings 已有实现，本包将其语义提炼为 hook 形态供 Local/Cloud 复用，Settings 切换到 hook（行为不变，既有 T1 用例全数保绿为回归门）。
3. **网络中断先查真态**：写失败且属网络类（fetch reject/5xx 连接类）→ 保存键禁用+「状态未知，正在核对」→ invalidate+refetch 成功后按真态恢复五态之一；真态未核回前禁止再提交（防双写）。

### 2. 生效态独立反馈（保存 ≠ 生效）

- **LocalWorkbench**：期望配置卡（草稿在编辑=未保存/已保存待生效）与进程实况卡（运行中实例+其 revision）分离；`revision 一致=已生效 / 不一致=待生效（应用后核对）/ 进程缺席=未运行`。三态徽章文案与色彩双通道（Q10 纪律）。
- **CloudWorkbench**：凭据区仅显示设置状态（已设置/未设置/掩码形态），保存回执只报「已保存」不冒充「已验证」；可路由模型数等派生量标注来源与时间（复用 W2 SourceBadge）。
- **SettingsWorkbench**：沿用 U3 版本确认+事务续查；补「保存→生效核对」行（config_version 轮询到位后由「核对中」转「已生效 N」或「与远端不一致」）。

### 3. 提交前目标/影响范围确认行

保存确认行（U3 确认行形态复用）：Local=「将写入 engine X 参数（revision N→M）」；Cloud=「将写入 preset Y（凭据仅掩码不回显）」；Settings=域清单+预期 config_version 推进。目标变更（换 engine/换 preset）→ 确认行重出（D1）。

### 4. 离开脏表单可取消

shell 层 hash 路由守卫：脏表单在场时点六 nav 入口/深链跳转 → 内联确认条（「有未保存更改：离开 / 留在此页」），取消=原地不动。**不做 beforeunload 拦截**（reload/关闭沿浏览器默认；:42 reload 边界语义不变——草稿为组件内存态，不入 URL 不入 entryState）。

## AC-23 落地矩阵

| AC 项 | 取证 |
| --- | --- |
| 双击保存仅一次写请求 | Vitest×3（每工作台一例：双击→恰 1 次写 POST） |
| 第二窗口更改（冲突） | Settings 既有 T1 用例保绿；Local/Cloud 补同构用例（版本轮询推进∧草稿在场→冲突态+三动作） |
| 保存但进程未生效 | Local 双卡 revision 不一致徽章用例（保存回执「已保存」与生效徽章「待生效」同屏并存） |
| 升级断线与回退 | 写请求网络失败→核对态→refetch 真态恢复（Vitest 注桩+e2e offline route 注桩） |
| D1 目标变化重确认 | 换 engine/preset 时确认行重出用例 |
| D3 默认真实调用为零 | 无新增调用面声明+静态走查（表单无试调用钮） |
| 窄视口可达+无横向溢出 | e2e 390×844 主操作可达+scrollWidth 断言（Q10 模式，8 project 矩阵） |

e2e 主链（新 `e2e/actions.spec.ts`）：编辑→保存→生效徽章流转→第二窗口冲突→三动作→恢复，一条真实跨状态走通；Vitest 覆盖状态转换/焦点/请求次数（phase-4 交付段要求）。

## 交付与回退

- 单 PR `console-actions`（0.1.63）：改动面=三工作台+`shell/useSaveGuard.ts`+`e2e/actions.spec.ts`；不拆多 PR（五态验收口径一体，拆则割裂）。gateway 零改动；版本位/CHANGELOG 归发版 PR。
- 回退：纯控制台面，revert 单 PR 即回退；无存储/契约影响（复测深链与已保存配置按 phase-4 交付段执行）。
- 门禁：console vitest+tsc+lint 净；e2e 8 project 矩阵；`product-e2e`；双链评审（整体层+Mac 交接面）通过后合入。

# v0.1.45 — Q10 六工作台打磨 + 空池删除（工作单 39cc 2026-12-17，托管 vince-pc）

**模式**：三版串行（0.1.45→46→47）第一棒；上版 0.1.44 已合入打 tag（main=b7847f4）。
**改派**：Q10 原排期 Mac A 线，随本工单改派 vince-pc（预告已发，无在飞照准先例）。

## 0. 迁前审视（按 docs/architecture/migration-review.md）

| 项 | 纳入/保留/延期 | 理由 |
|---|---|---|
| 空池删除（T1） | 纳入 | 工单明确；池写面唯一写者=管理API（R2），删除=PUT 全量替换语义内移除键，无新写口 |
| 剪贴板兜底（T2） | 纳入 | F07 收口；复制点现状仅 StatusWorkbench 1 处，clipboard.ts 单点统一后后续复制点强制走同口 |
| Drawer 焦点闭环（T3） | 纳入（组件层一次实现） | F11 四契约在 ui-kit Drawer 单点实现=全站调用方同时受益；不改各调用方 props 形 |
| E2E 矩阵（T4） | 纳入 | 四视口×双主题已有门禁骨架；本版补「有数据/异常态」语义用例（500/受限/剪贴板禁用） |
| 路由内核 | 不适用 | 本版零网关选路改动（仅 pools 管理面写口复用） |
| 单文件 HTML/离线安装 | 保留 | 本版前端改动不引入新依赖（clipboard.ts 手写、无 npm 新包） |

**红线**：不吞失败（红灯即停）、不删减测试、池删除走既有 CAS 全量替换写口零新面。

## 1. 设计

### T1 空池删除（PoolEditorPanel.tsx）
- 仅编辑态（`!draft.isNew`）渲染「删除路由池」按钮（danger 形）；
- `candidates.length > 0` → disabled + title/旁注「请先清空候选模型后再删除」；
- `candidates.length === 0` → 启用；点击 → `window.confirm` 二次确认（文案含池名）；
- 确认后走 `PUT /admin/pools`（复用既有保存写口与 CAS 形：expected_revision + pools
  全集去掉该池）；200 → 关抽屉+刷新列表+左列表定位消失；409 → 保留抽屉，错误带
  current_revision 提示重试；其余错误如实浮出不清输入。

### T2 剪贴板兜底（F07）
- `packages/console/src/lib/clipboard.ts`：`copyTextWithFallback(text): Promise<CopyVerdict>`
  ——`navigator.clipboard` 缺失（非安全上下文/旧内核）或 `writeText` reject → 回落
  隐藏 `<textarea>` select+`document.execCommand("copy")`；仍失败 →
  `{ ok: false, manual: true }`，调用方展开**只读已选中文本框**引导手动 Ctrl+C；
- **绝不假报「已复制」**：verdict 驱动 UI（StatusWorkbench「复制片段」按钮态三形：
  已复制/已回落复制/需手动复制（文本框展开））；
- 全站复制点统一接此口（现 1 处；测试注入 stub 覆盖三形）。

### T3 Drawer 焦点闭环（F11，ui-kit 单点）
- `Drawer.tsx` 增：①open 时初始焦点落面板首个可聚焦元素（无则面板本身 tabIndex=-1）；
  ②Tab/Shift+Tab 在面板内循环（keydown 拦截首尾回绕）；③Esc 关闭（既有）；
  ④关闭时焦点恢复到打开前 `document.activeElement`（open 翻转时登记）；
- 键盘契约 4 项组件层单测（jsdom 键盘事件驱动）；调用方零改动。

### T4 六区与 E2E 矩阵
- 六区（status/pools/cloud/local/usage/settings）加载/空态/错误三态与长文本防溢出
  抽查（390×844 无横向溢出断言，既有 e2e 同款 `scrollWidth <= innerWidth`）；
- e2e 补「有数据」（种子池/种子 providers 呈现）与「异常态」（网关 500 注入→错误
  如实浮出；凭据受限态；clipboard.writeText reject→手动复制回落框）用例，
  4 视口×亮暗=8 project 全跑（既有矩阵）。

## 2. 实施序（TDD）

| # | 任务 | 依赖 |
|---|---|---|
| T2 | clipboard.ts + StatusWorkbench 接入（RED→GREEN：三形 verdict 钉） | — |
| T3 | ui-kit Drawer 焦点闭环（RED→GREEN：4 键盘契约组件单测） | — |
| T1 | PoolEditorPanel 空池删除（RED→GREEN：禁用/启用/确认/CAS 409 钉） | — |
| T4 | 六区三态+E2E 矩阵补充（有数据/异常态/溢出） | T1–T3 |
| T5 | 台账（schedule 0.1.44 已发+0.1.45 本块、baseline 重建行）+CHANGELOG+bump 0.1.45 | 全部 |

**验收**：gateway pytest 全量 + console vitest/tsc/build + e2e 8-project + bin 面；
全绿 → 台账 → bump → tag v0.1.45 → 合入 main（红灯即停，禁止绕过）。

**裁决预留（全局纪律 3）**：0.1.46 稳定性门禁=1h 压测；0.1.47 维持确定性路由内核
（不引入 latency-aware，仅文档记录审视结论）。

# S1 实施方案 · profile 导出与离线校验（FR-24 / AC-24 / T-24）

[总纲](plan.md) · [阶段五](phase-5.md#s1) · [进度](progress.md) · 分支 `profile-export` · 版本位 0.1.64

> **D7 裁决（2026-12-25 用户弹窗原文，已入台账）**：「你从mac端同步到linux端进行就可以，mac端已经生产使用，linux端暂时还没有。」——同步方式=**手动文件交换**（计划推荐项采纳）+部署事实单向 **Mac→Linux**（源=Mac 生产机，目标=Linux 机）；Linux→Mac 回向保留为后续按需扩展注记，不阻塞 S1–S3。phase-5 原双向验证条款按部署事实收窄为单向+回向扩展项。

## 迁前审视（按 migration-review.md）

- **迁移面盘点**：无新增 IF 迁移面——profiles 事实源=网关 `/admin/profiles`（既有端点族）；本包**只读既有配置代**生成导出文件，**零写端点**（gateway 零改动，D2 不适用）。
- **纳入**：FR-24 全项——最小配置包（schema_version+源产品版本+导出时间+已选条目：profile ID/kind/models 逐字段白名单）；排除域钉死（凭据及指纹、地址、路径、绑定、账号、运行时、日志、历史快照）；仅允许已支持 kind（`cloud|engine`）；导出前模型清单展示（业务信息提示）。
- **保留**：`/admin/config/export`（Q09 脱敏导出）为**整代备份语义原样保留**，本包的 profile 选择性导出与其**并存不混用**（FR-24 明文：禁止将本导出直接用于整代恢复——导出文件带 `kind: "profile-export"` 标记与恢复面互斥）。
- **延期**：S2 差异预览/S3 应用（后续包）；目标端语义校验的写面归 S3。
- **不适用**：D2；URL 面不扩（导出经 Blob 下载，不入 URL）。
- **红线核对**：D3 默认真实调用为零（导出纯本地读+组装）；AC-24 各排除域合成标记检查。

## 设计

### 1. 导出文件定形（phase-5「S1 文件定形」钉 + D7 单向）

```jsonc
{
  "atlasfabric_profile_export": 1,     // 格式标记（与 config_export:1 互斥语义）
  "schema_version": 1,
  "source_product_version": "0.1.64",  // 源产品版本
  "exported_at": "<ISO8601>",
  "profiles": [                         // 按 ID 排序；models 保序
    { "id": "…", "kind": "cloud|engine", "models": ["…"] }
  ]
}
```

- 字段白名单=ID/kind/models 三项逐字段（FR-24 明文）；`credential_ref`/`ingress`/`enabled`/`source`/`note` **一律不导出**（排除域）。
- 仅允许已支持 kind：源数据 kind ∉ {cloud, engine} → 该条目跳过并计入排除清单展示（不静默丢）。
- 排序：profiles 按 ID 字典序；每条 models 保源顺序（phase-5 明文）。

### 2. UI 落点：SettingsWorkbench 新增「Profile 导出（跨机携带）」卡

- 复用 S7-⑥ 高级诊断折叠区（导入向导 S2 同域），列 `/admin/profiles` 现有声明（经 upstreams 客户端既有读面，零新端点）。
- 勾选条目（默认全不选）→ 实时展示**模型标识清单**（业务信息提示，FR-24 明文导出前展示）+ **排除项说明**（固定文案列排除域）。
- 「导出选中」→ 组装 → Blob 下载 `atlasfabric-profiles-<date>.json`；超限（1 MiB / 500 条，phase-5 建议）→ **整体拒绝**并明示计数（不做截断）。
- 独立按钮「导出全部（整代备份）」沿用既有 `/admin/config/export` 面不动（语义并存声明）。

### 3. 客户端与纯函数核

- `lib/profileExport.ts`：`buildProfileExport(profiles, selectedIds, meta)` 纯函数（组装+白名单过滤+排序+超限检查+kind 过滤）+ `PROFILE_EXPORT_LIMITS = { maxBytes: 1_048_576, maxEntries: 500 }`。
- 导出读取**同一有效配置代**：单次 GET `/admin/profiles` 快照内组装（不做多次读取拼接）。

## AC-24 落地矩阵

| AC 项 | 取证 |
| --- | --- |
| 排除域合成标记 | 源 profiles 各排除域字段塞合成标记（credential_ref/ingress/note 等）→ Vitest 断言导出字节**不含**任何标记串+错误提示不泄 |
| 未知版本/损坏输入 | 目标端（S2 落地）先行——本包先钉**文件读取校验器** `validateProfileExportFile`（未知 schema_version/嵌套额外字段/重复 ID/超限/损坏 JSON 全拒，revision 不变语义留给 S3）单测 |
| 超限与恰好限制 | 499/500/501 条与字节限内/恰好/超限各一例（恰好=合法通过） |
| 重复 ID | 源数据重复 ID（理论不可达——网关唯一键）防御性拒绝用例 |
| 仅支持 kind | kind 合成值（如 "future-kind"）→ 跳过+排除清单展示用例 |
| 模型清单展示 | 导出前清单含所选 models 断言 |
| 窄视口/主题 | e2e 8 project 矩阵（zones 模式） |

## 交付与回退

- 单 PR `profile-export`（0.1.64）：`lib/profileExport.ts`+`SettingsWorkbench` 导出卡+e2e（actions 或新 export.spec）；gateway 零改动。
- 门禁：vitest+tsc+lint 净；e2e 8 project；双链评审（整体层+Mac 交接面）通过后合入。
- 回退：revert 单 PR（纯控制台面新增卡，无存储/契约影响）。

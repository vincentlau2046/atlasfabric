# S1 实施方案 v1.1 · profile 导出与离线校验（FR-24 / AC-24 / T-24）

[总纲](plan.md) · [阶段五](phase-5.md#s1) · [进度](progress.md) · 分支 `profile-export` · 版本位 0.1.64

> **v1.1（2026-12-25）**：按整体层评审票（#236 评论 8070278877）落 S1-P1～P6——定形键名回齐 `source_version`+五顶层键（含 `atlasfabric_profile_export` 标记，phase-5 定形示例本分支同步改五键防 S2 自拒）；文件定形硬规则补漏（空条目集拒/TextEncoder UTF-8 原始字节/恰好限值用例/ID 正则+大小写冲突+`fabric-` 保留前缀/校验器严格拒 vs 组装器跳过分写/AC-24a 同名模型=同条目内重复）；AC-24/24a 归属表（重复对象键划 S2 服务端 `object_pairs_hook`，S1 `JSON.parse` 已知边界钉死）+revision 不变三重取证（纯函数+HTTP 写计数=0+前后 revision）+`default_route` 补排除清单+条目级三键白名单+console spy；数据源单读 `/admin/profiles` dict map（不碰 bindings 地址域）+码元排序；D7 台账真落（本 PR 补 progress.md 行+phase-5/T-24 注记+收窄边界三条款）；审视格式补齐+真下载 e2e。

> **D7 裁决（2026-12-25 用户弹窗原文；progress.md 台账行随本 PR 真落，另随 #235 台账 PR 并轨）**：「你从mac端同步到linux端进行就可以，mac端已经生产使用，linux端暂时还没有。」——同步方式=**手动文件交换**（计划推荐项采纳）+真实生产部署同步方向=**Mac→Linux**（源=Mac 生产机，目标=Linux 机）；**收窄边界（三条款，防 S2/S3 验收分歧）**：① 真实跨机生产同步验收只跑 Mac→Linux；② **本地合成夹具/临时 root 的双向代码路径注入用例保留**（不涉生产数据——防导入实现按方向硬编码；AC-26「两方向分别注入」在合成环境照常执行）；③ 重审窗口=Linux 侧具备生产配置接收需求或用户发起 Linux→Mac 时。

## 迁前审视（按 migration-review.md，含 P6 补齐）

- **迁移面盘点**：无新增 IF 迁移面——profiles 事实源=网关 `/admin/profiles`（既有端点族）；本包**只读既有配置代**生成导出文件，**零写端点**（gateway 零改动，D2 不适用）。
- **A 清单合并说明（P6-①）**：A01–A12 均已关闭不重开；其中 **A07 配置统一与「模型库原地只引用」边界**为本包保留约束——S1 导出只含模型标识字符串引用，不携带模型文件路径、模型库文件内容或包目录引用。
- **纳入**：FR-24 全项（见 §1 定形与 §2 UI）；AC-24/24a 归属表（§4）。
- **可行备选与取舍（P6-②）**：备选=「调 `/admin/config/export` 拿脱敏导出后前端裁剪」——不取：FR-24 已指出其 profiles 仍带 `credential_ref`，且混入 bindings 地址域/keys 指纹域，前端先接触更多敏感域再删不如**直接单读 `/admin/profiles` 白名单组装**（数据流源头不碰排除域）。取后者。
- **保留**：`/admin/config/export`（Q09 脱敏导出）**整代备份语义原样保留**，与 profile 选择性导出**并存不混用**（导出文件带 `atlasfabric_profile_export: 1` 标记与恢复面互斥；`validateProfileExportFile` 拒 `atlasfabric_export: 1`，反向亦然）。
- **延期**：S2 差异预览/S3 应用；重复对象键的服务端拒重（归属 S2，见 §4 归属表）。
- **不适用**：D2；URL 面不扩（Blob 下载不入 URL）。
- **进入实现的最小记录（P6-③）**：设计状态=整体层有保留同意（v1.1 落六钉后增量抽查放行）｜裁决日期与范围=2026-12-25 D7 同步方式（弹窗原文入台账）+S1 全域｜保留项=A07 只引用边界/Q09 整代备份并存/合成双向注入用例保留｜必验平台与隔离方式=vince-pc Linux（chrome 8 project+vitest 隔离 jsdom）+Mac darwin 终审（e2e 隔离 root 不碰生产）｜回退动作=revert 单 PR（纯控制台新增卡）｜负责端=vince-pc Atlasfabric-F4。
- **红线核对**：D3 默认真实调用为零（纯本地读+组装+下载，§4 计数断言）；AC-24 排除域合成标记全键覆盖。

## 设计

### 1. 导出文件定形（P1/P2：五顶层键=phase-5 定形同源；phase-5.md 示例本分支同步改）

```jsonc
{
  "atlasfabric_profile_export": 1,   // 格式标记（P1：与 atlasfabric_export 互斥，落实 FR-24 恢复互斥）
  "schema_version": 1,
  "source_version": "0.1.64",        // P1：phase-5 定形原名（诊断字段）；UI 经 meta=__APP_VERSION__ 传入
  "exported_at": "<ISO8601>",        // P1：meta 传入，纯函数不调 new Date()（确定性测试）
  "profiles": [                       // 按 ID 码元字典序排序；models 保源顺序
    { "id": "…", "kind": "cloud|engine", "models": ["…"] }   // 条目级三键白名单（P3-③）
  ]
}
```

- **校验器顶层键白名单=恰五键**（P1-③）：`validateProfileExportFile` 只接受 `atlasfabric_profile_export === 1` 且顶层恰此五键——既拒 `atlasfabric_export: 1`（整代脱敏导出混入）也拒未知标记/未知字段。phase-5.md「S1 文件定形」示例同步为五键（防 S2 按旧四键拒掉 S1 自己的导出）。
- **字段白名单**：条目只取 `id`（来自 dict map 外层键，P4）/`kind`/`models` 三项；源 8 键（`_PROFILE_KEYS`）中 **`credential_ref`/`ingress`/`enabled`/`source`/`note`/`default_route` 全部不导出**（P3-⑤：`default_route` 为补齐的第 8 键；地址类 `base_url` 在 bindings 域，本功能不读 bindings）。
- **仅支持 kind**：组装器对源数据 kind ∉ {cloud, engine} → **跳过+计入排除清单展示**（不静默丢）；校验器对**输入文件**遇未知 kind → **严格拒绝**（P2-④ 两方向分写）。
- **排序**：`profiles` 按 `id` **码元字典序**（`(a,b)=>a.id<b.id?-1:a.id>b.id?1:0`，不用 `localeCompare`——跨环境确定性，P4-③）；`models` 保源顺序。
- **空条目集拒绝（P2-①）**：文件 `profiles: []` 拒；UI 未勾选=「导出选中」禁用；勾选项被 kind 过滤后有效集为空=禁导出+明示原因（不产空包）。
- **UTF-8 原始字节限长（P2-②）**：一律 `new TextEncoder().encode(text).length`（禁 `.length` UTF-16 码元数）；序列化文本 UTF-8 字节 > `1_048_576` 整体拒绝不截断；Blob MIME=`application/json;charset=utf-8`。恰好 `1_048_576` 通过 / `1_048_577` 拒绝各一例。

### 2. UI 落点：SettingsWorkbench「Profile 导出（跨机携带）」卡

- 复用 S7-⑥ 高级诊断折叠区（S2 导入向导同域）；数据源=**单发一次 `GET /admin/profiles`**（P4：dict map `{revision, profiles, instance, config_version}`，**不走 `fetchUpstreamsLayered`**——不碰 bindings 地址域，同一有效配置代快照）。
- 勾选条目（默认全不选）→ 实时展示**模型标识清单**（业务信息提示）+**排除项说明**（固定文案列字段名：`credential_ref`/`ingress`/`enabled`/`source`/`note`/`default_route`/地址类（bindings 域不读）——**只列字段名与原因，不回显 `note`/`credential_ref` 值**，P3-④）。
- 「导出选中」→ `buildProfileExport` 组装 → Blob 下载 `atlasfabric-profiles-<date>.json`；超限整体拒绝+明示计数。

### 3. 客户端与纯函数核（P4 签名）

- `lib/profileExport.ts`：`buildProfileExport(profiles: Record<string, ProfileSpec>, selectedIds: readonly string[], meta: { sourceVersion: string; exportedAt: string })` 纯函数——`Object.entries` 外层键映射为条目 `id`；kind 过滤跳过+排除清单；models 逐元素防御性过滤非 string 后保序；TextEncoder 字节限检。`validateProfileExportFile(text: string)` 纯函数——五顶层键/标记互斥/id 正则（`/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/`，等价 `config.py:467 _SAFE_SEGMENT`）/**重复 ID 拒+小写折叠查重**（P2-③；用例挂校验器——dict map 输入构造不出重复键）/kind 严格拒/models 非空字符串数组+拒 `fabric-` 保留前缀（`_fabric_namespace_conflicts` fail-closed 语义）/条目级三键白名单/空集拒/UTF-8 限。`PROFILE_EXPORT_LIMITS = { maxBytes: 1_048_576, maxEntries: 500 }`（条目数按输出 `profiles.length`）。

### 4. AC-24 / AC-24a 归属表（P3-①）与取证

| AC 项 | 归属 | S1 取证 |
| --- | --- | --- |
| 排除域合成标记（字节） | S1 | 源 8 键非白名单域各塞合成标记 → 导出字节**不含**任何标记串（逐键断言） |
| 排除标记不泄日志/提示 | S1 | spy `console.error/warn`+页面错误 DOM 均不含标记；排除说明只列字段名（P3-④） |
| 未知 schema_version/损坏 JSON | S1（校验器） | 未知版本/坏 JSON 全拒 |
| **重复对象键** | **S2 服务端 preview**（`json.loads(..., object_pairs_hook=拒重)` 对原始文件字节）；S1 浏览器 `JSON.parse` 检不出=**已知边界钉 S2 必落** | S1 不取证（spec 记边界） |
| 条目内嵌额外字段 | S1（校验器） | 条目塞 `note`/`credential_ref` 等 → 拒（P3-③） |
| 重复 ID+大小写冲突 | S1（校验器） | `profiles` 数组两个同 `id` 元素/仅大小写异 → 拒 |
| `fabric-` 保留前缀 | S1（校验器） | models 含 `fabric-x` → 拒 |
| 同名模型（AC-24a 口径，P2-④） | S1 | **同一 profile `models` 数组内重复模型名** → 拒；**跨 profile 同名合法**（D4 #92 解除，`<profile>/<model>` 寻址）——严禁误拒 |
| 恰好 1 MiB / +1 字节 | S1 | 恰好通过 / 多一字节拒（每次仅改一个变量） |
| 500 条恰好 | S1 | 499/500/501 三例（500=合法通过） |
| 空条目集 | S1 | 文件 `[]` 拒+UI 双禁用路径 |
| **目标 revision 不变/无写入** | S1 | ①纯函数无副作用；②导出+校验全链 **全局请求计数**（`page.on("request")` 非 GET/HEAD/OPTIONS，任何路径皆计）=0 且零推理/探测外呼（D3）；③并行 worker 共享网关下全局 revision 会被种子合法推进——e2e 不变量收敛为**本页零写**（M3 实现票对齐），三域写入精确断言随 S2（零写预览）/S3 |
| 真下载链（P6-④） | S1 | Playwright `waitForEvent("download")` → 读落盘原始字节 → 过 `validateProfileExportFile`+`Buffer.byteLength`≤1 MiB+含所选条目+不含排除标记；390×844 `scrollWidth` 无横向溢出 |

## 交付与回退

- 单 PR `profile-export`（0.1.64）：`lib/profileExport.ts`+Settings 导出卡+e2e（真下载链）；gateway 零改动。规格文同步：phase-5.md 定形示例五键+开头 D7 注记、phase-3-5-tasks.md T-24 注记、progress.md D7 行（本 PR 真落）。
- **T-24 跨包证据落位写实（P5-④+Mac J1）**：S1 交付=字段白名单+排除标记扫描+**本机源侧导出样本**；Mac 生产机真实导出样本→Linux 目标端真实交换样本依赖 S2/S3 就绪后由 Mac 配合产出——**T-24 跨端样本验收窗口在 S3 闭环后回填**（不阻塞 S1 合入，S1 不虚报闭环；「Mac 端真实导出样本产出」列入阶段五 Mac 配合点）。**J1 取证形式句**：跨端真实样本进仓/进评论的证据形式=文件 SHA256+字节长+人工摘录脱敏片段；真实导出文件本体（真实 profile ID/模型名）不进公开仓、不进评论附件。
- 门禁：vitest+tsc+lint 净；e2e 8 project；双链评审通过后合入。回退：revert 单 PR。

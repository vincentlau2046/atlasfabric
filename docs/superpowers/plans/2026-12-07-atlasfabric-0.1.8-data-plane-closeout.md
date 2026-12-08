# AtlasFabric 0.1.8 ④数据面收尾 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 完成导入第二批（观测数据域 metadata-only 转换导入 + 已装能力包清单导入域）与 AF 自管数据升级/回滚演练，补齐 A07 数据面与 A12-G3 导入域缺口。

**Architecture:** 复用 0.1.6 导入桥的 预览→确认→CAS写入 形态：`/admin/import/preview|apply` 增加可选 `domain` 字段（缺省 `config` 完全向后兼容），观测域与包清单域各自产出 metadata-only 台账（`data/import_observability.json`、`data/import_packs.json`，与既有 `data/import_state.json` 同模式），**不复制原始行数据、不搬权重、不复制 runtime**。升级/回滚 = 新 `upgrade.py`：迁移前置检查 → 整代备份（`data/backups/<ts>-<tag>/`）→ 迁移；失败保留上一完整代。

**Tech Stack:** 网关 Python stdlib（sqlite3 只读 URI、json、hashlib、shutil；无新依赖）；console 复用 react-query/apiFetch/`@atlaswork/ui-kit`；e2e 沿用 `scripts/acceptance/product-e2e.sh` 的 curl+node 断言形态。

**Spec:** `docs/architecture/atlasfabric-0.1.x-completion.md` §2「0.1.8 · ④ 数据面收尾」（A07 纳入 + A12-G3）；迁移前审视见同文档 §1。

## Global Constraints

- 版本位：`packages/product/package.json` `0.1.7` → `0.1.8`，只动 patch 位；CHANGELOG.md 加一行；一切经 PR、conventional commits、main 直推禁止。
- TDD RED→GREEN：每个任务先写失败测试再实现；不吞退出码（e2e 管道不加 tail）。
- **metadata-only 红线**：观测域导入只写聚合 metadata 台账，绝不把 IF `request_log.db` 原始行写入 AF 根。
- **包清单红线**：只读 `packs/state.json` 产出处置台账；不搬模型权重、不复制 runtime、不写 AF `engines.json`/`config/keys.json`。
- **keys 域绝不写入**（0.1.6 语义延伸到全部三个 domain）。
- fixture 脱敏：e2e/单测夹具用合成名（`if-model-*`、合成数值），不夹带真实模型名/价格/provider 组合。
- 向后兼容：`domain` 缺省 = `config`，既有 0.1.6 e2e step 25 与 `previewImport(sourcePath)` 单参调用必须原样保持绿。
- 网关 sqlite 一律只读打开源库（`file:...?mode=ro` URI），绝不写 IF 侧文件。
- worktree 隔离（/tmp，显式基点）；commit 用显式路径 `git add`。

## Review Focus

按最可能咬人排序（每条已钉入对应任务的测试步骤）：

1. **IF 网关在跑、`request_log.db` 带 `-wal/-shm`**（vince-pc 现网实况）：只读 URI 打开不得报错、不得写源文件；WAL 存在时预览仍给出一致计数 → Task 1 Step 1 测试 A。
2. **`packs/state.json` 含 failed 安装条目（`installed_at`/`ownership` 为 null）**（vince-pc 真实形态）：预览须如实呈现 `recorded_only` 处置，不得 crash 或丢条目 → Task 3 Step 1 测试 B。
3. **40 万行级 `request_log`**：聚合必须在 SQL 内完成（GROUP BY + COUNT/SUM），禁止 Python 端逐行装载；models 列表封顶 200 带 `truncated` 标志 → Task 1 Step 1 测试 C。
4. **同指纹重复 apply 且台账被手工删除**：台账缺席时须重写（幂等写、无重复副作用），不得误报 noop → Task 2 Step 1 测试 C。
5. **未来版本库（`user_version` > SCHEMA_VERSION）**：永不降级、`migration_pending` 判 False、启动不做备份迁移动作 → Task 5 Step 1 测试 D。

---

### Task 1: 观测域源读取器 + 只读预览（importer.py）

**Files:**
- Modify: `packages/product/gateway/atlasfabric_gateway/importer.py`
- Test: `packages/product/gateway/tests/test_importer.py`

**Interfaces:**
- Consumes: 既有 `ImportSourceError`、`_state_load`、模块级 `json`/`hashlib`/`sqlite3` 导入形态。
- Produces:
  - `IMPORT_DOMAINS: tuple[str, ...]` = `("config", "observability", "packs")`
  - `_stat_fingerprint(source: Path, names: list[str]) -> str` — 对 names 中实际存在的文件按 `(name, size, mtime_ns)` 排序后 sha256；一个都不存在 → `ImportSourceError`。
  - `_load_observability(source: Path) -> dict` — 键：`request_log`/`power`/`token_stats`（任一可缺，`partial` 说明列表）/`fingerprint`/`files`（参与指纹的文件名列表）。`request_log` = `{rows, first_ts, last_ts, truncated, models: [{model, requests, tokens_in, tokens_in_cached, tokens_out}]}`（SQL GROUP BY 聚合，models 按 requests 降序封顶 200）；`power` = `{device_rows, gpu_rows, first_ts, last_ts}` 或 None；`token_stats` = `{sources: [..], days: int}` 或 None。
  - `preview_observability(root: Path, source: Path) -> dict` — 返回 `{"domain": "observability", "source_fingerprint": str, "request_log": …, "power": …, "token_stats": …, "partial": [...], "previous": <台账 dict|None>}`（无密钥值、无原始行）。

- [ ] **Step 1: 写失败测试**（`test_importer.py` 追加，沿用既有 tmp-root fixture 风格）

```python
# 测试 A（Review 1）：源含 request_log.db + 同名 -wal 文件 → 预览成功且源文件 mtime 未变
def test_observability_preview_readonly_with_wal(tmp_root, if_root):
    ...  # 建 sqlite 库 + 2 行 requests，touch -wal；preview_observability 正常返回；
         # 断言 request_log.db 与 -wal 的 st_mtime_ns 与预览前一致

# 测试 B：三源齐备的标准预览（合成数据）
def test_observability_preview_metadata(tmp_root, if_root):
    ...  # request_log 2 模型 3 行 + device_power_samples 2 行 + token-stats.json 1 源 2 天
    out = importer.preview_observability(tmp_root, if_root)
    assert out["domain"] == "observability"
    assert out["request_log"]["rows"] == 3
    assert out["request_log"]["models"][0]["model"] == "if-model-a"   # 按 requests 降序
    assert out["request_log"]["models"][0]["tokens_in"] == 合计值
    assert out["power"]["device_rows"] == 2
    assert out["token_stats"]["days"] == 2
    assert out["previous"] is None

# 测试 C（Review 3）：>200 模型 → truncated=True 且 models 长度恰 200
# 测试 D：request_log.db 与 token-stats.json 都缺 → ImportSourceError；只缺其一 → partial 非空
# 测试 E：库文件损坏（截断）→ ImportSourceError（端点 400 语义）
# 测试 F：重复预览 → fingerprint 稳定（同 stat）；源内容变化（改 mtime_ns）→ fingerprint 变
```

- [ ] **Step 2: 跑测试确认失败** — `cd packages/product/gateway && python3 -m pytest tests/test_importer.py -k observability -v`，预期 FAIL（`AttributeError: ... preview_observability`）。
- [ ] **Step 3: 实现** — `_stat_fingerprint`、`_load_observability`、`preview_observability` 按 Interfaces 落地。要点：sqlite 用 `sqlite3.connect(f"file:{path}?mode=ro", uri=True)`；聚合单条 SQL `SELECT model, COUNT(*), SUM(tokens_in), SUM(tokens_in_cached), SUM(tokens_out) FROM request_log GROUP BY model ORDER BY 2 DESC LIMIT 201`（取 201 判 truncated）；时间范围 `MIN/MAX(ts)`；`token-stats.json` 顶层为 `{source: {date: {model: {...}}}}`，sources=顶层键、days=全部 date 去重计数。
- [ ] **Step 4: 跑测试确认通过**（同命令，预期全 PASS）+ 全量 `python3 -m pytest tests/test_importer.py -q` 无回归。
- [ ] **Step 5: Commit** — `git add packages/product/gateway/atlasfabric_gateway/importer.py packages/product/gateway/tests/test_importer.py && git commit -m "feat(import): 观测数据域只读预览（metadata-only 聚合）"`

### Task 2: 观测域 apply（确认门 + 台账 + noop）

**Files:**
- Modify: `packages/product/gateway/atlasfabric_gateway/importer.py`
- Test: `packages/product/gateway/tests/test_importer.py`

**Interfaces:**
- Consumes: Task 1 `_load_observability`/`preview_observability`；既有 `_state_write`（原子台账写）、`config.now_iso()`。
- Produces:
  - `apply_observability(root: Path, source: Path, confirmed: bool = False, expected_fingerprint: str | None = None) -> dict` — 未确认 → `ImportConfirmationRequired`；源不可解析 → `ImportSourceError`；指纹不符 → `ImportSourceError`（stale preview）；同指纹且台账 `status=="applied"` → noop（返回既有 applied_at）；否则写台账 `root/"data"/"import_observability.json"` = 预览 metadata + `{status: "applied", applied_at}`，返回 `{status: "applied", fingerprint, applied_at, summary: {rows, device_rows, days}}`。**无冲突概念**（metadata-only，不碰 AF 现存配置），不接 `ImportConflict`。

- [ ] **Step 1: 写失败测试**

```python
# 测试 A：未确认 → ImportConfirmationRequired，台账文件不存在
# 测试 B：confirmed + expected_fingerprint 绑定 → applied；台账含 rows/device_rows/days 汇总与 applied_at；
#         断言 AF 根除台账外无新文件（metadata-only 红线：无原始行落库）
# 测试 C（Review 4）：applied 后删台账 → 再 apply 同源 → 重新 applied（不误报 noop），两次结果一致
# 测试 D：applied 后原样再 apply → noop 且 applied_at 为首次值
# 测试 E：expected_fingerprint 与源现状不符（改 mtime_ns）→ ImportSourceError
```

- [ ] **Step 2: 跑测试确认失败**（`-k observability_apply`，预期 FAIL）
- [ ] **Step 3: 实现 `apply_observability`** — 结构对照既有 `apply()`：确认门 → `_load_observability` → 指纹绑定 → 台账 noop 复核（`_state_load` + 指纹 + status）→ 写台账。无 CAS 重试循环（不写 config stores）。
- [ ] **Step 4: 跑测试确认通过** + 全量 test_importer.py 无回归。
- [ ] **Step 5: Commit** — `git commit -m "feat(import): 观测域确认写入 metadata 台账（noop 幂等）"`

### Task 3: 已装能力包清单导入域（读 state.json → catalog 比对处置）

**Files:**
- Modify: `packages/product/gateway/atlasfabric_gateway/importer.py`
- Test: `packages/product/gateway/tests/test_importer.py`

**Interfaces:**
- Consumes: Task 1 `_stat_fingerprint`、Task 2 台账模式；`packs_mod.load_catalog()`（`packs.py:32`，返回 `list[dict]`，条目含 `pack_id`）。
- Produces:
  - `preview_packs(root: Path, source: Path) -> dict` — `{domain: "packs", source_fingerprint, packs: [{pack_id, pack_version, status, stage, installed_at, gpu_devices, error}], catalog_match: [{pack_id, in_af_catalog, guidance}], previous}`。`guidance`：`in_af_catalog=True` → 「AF catalog 已有条目，可在 AF 侧 packs 安装」；False → 「AF catalog 无对应条目，已记录待补（真实 catalog 落地后可装）」；`status != "installed"` → 追加「IF 侧未完成安装，仅记录」。
  - `apply_packs(root, source, confirmed=False, expected_fingerprint=None) -> dict` — 语义与 `apply_observability` 全同（确认门/指纹绑定/noop/台账原子写），台账 `root/"data"/"import_packs.json"`；**绝不触碰权重/runtime/engines.json**。

- [ ] **Step 1: 写失败测试**

```python
# 测试 A：state.json 两条目（1 installed + ownership.gpu_devices=["0"]；1 failed + null installed_at）
#         → 预览两条都呈现，failed 条目 stage/error 如实透出，无 crash
# 测试 B（Review 2）：failed 条目（installed_at/ownership 均 null）处置 = recorded_only 语义 guidance
# 测试 C：catalog 比对 — fixture 用 AF catalog 真实存在的 pack_id（llm.stub-echo）与不存在者各一
#         → in_af_catalog 分别 True/False，guidance 文案分型
# 测试 D：packs/ 目录缺 state.json → ImportSourceError
# 测试 E：apply 全链 — 未确认 400 / confirmed applied + 台账 / 重复 noop / 删台账重写（同 Task 2 形态）
# 测试 F：apply 后断言 AF 根 engines.json 未被创建/未变（包清单红线）
```

- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现** — `_load_packs_state`（缺文件/坏 JSON → `ImportSourceError`）+ `preview_packs` + `apply_packs`；catalog 集合 = `{c["pack_id"] for c in packs_mod.load_catalog()}`（load_catalog 损坏抛 ValueError → 转 `ImportSourceError`）。
- [ ] **Step 4: 跑测试确认通过** + 全量回归。
- [ ] **Step 5: Commit** — `git commit -m "feat(import): 已装能力包清单导入域（catalog 比对处置台账）"`

### Task 4: 网关端点 domain 分发（/admin/import/preview|apply）

**Files:**
- Modify: `packages/product/gateway/atlasfabric_gateway/server.py`（`_handle_import_preview:538`、`_handle_import_apply:555` 及路由注册处 `:335`/`:337` 注释）
- Test: `packages/product/gateway/tests/test_import_http.py`

**Interfaces:**
- Consumes: Tasks 1–3 的 `preview_observability/apply_observability/preview_packs/apply_packs`、`IMPORT_DOMAINS`；既有 handler 骨架（`_import_source_of`、异常→状态码映射）。
- Produces: 请求体新增可选 `"domain"` 字段（`"config"`|`"observability"`|`"packs"`，缺省 `"config"`）；未知值 → `400 {"error": "invalid_import_domain"}`；observability/packs 的 apply 不接 `overwrite`（传入忽略，响应照旧）。config 路径行为逐字节不变。

- [ ] **Step 1: 写失败测试**（`test_import_http.py` 追加，沿用既有 HTTP fixture）

```python
# 测试 A：POST /admin/import/preview {source_path, domain:"observability"} → 200 且 domain=="observability"
# 测试 B：domain:"packs" → 200 且 catalog_match 键存在
# 测试 C：domain:"nonexistent" → 400 invalid_import_domain
# 测试 D：无 domain 字段 → 200 且响应含 upstreams 键（向后兼容，走 config 路径）
# 测试 E：observability apply 全链经 HTTP：未确认 400 → confirmed 200 applied → 重复 noop
#         （源为含观测数据的 tmp IF 根）
# 测试 F：packs apply 经 HTTP：confirmed → 200，台账存在
```

- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现** — handler 内 `domain = payload.get("domain", "config")`；非 `IMPORT_DOMAINS` 成员 → 400；按 domain 三路分派 preview/apply（config 走原 `importer_mod.preview/apply` 原样不动；observability/packs 无 ImportConflict 分支）。响应统一 `Cache-Control: no-store`。
- [ ] **Step 4: 跑测试确认通过** + 全量 `python3 -m pytest tests/ -q` 无回归（重点 test_import_http.py 0.1.6 既有用例原样绿）。
- [ ] **Step 5: Commit** — `git commit -m "feat(http): 导入端点 domain 分发（config/observability/packs，缺省向后兼容）"`

### Task 5: upgrade.py 升级/回滚演练机件（整代备份 + fail-closed）

**Files:**
- Create: `packages/product/gateway/atlasfabric_gateway/upgrade.py`
- Modify: `packages/product/gateway/atlasfabric_gateway/server.py`（启动序列在 `RequestLog(root / "data" / "requests.db")` 初始化前插入备份钩子；实现时以 `grep -n "RequestLog(" server.py` 定位实际调用点）
- Test: Create `packages/product/gateway/tests/test_upgrade.py`

**Interfaces:**
- Consumes: `RequestLog.SCHEMA_VERSION`（requestlog.py:47，现值 4）；`sqlite3` PRAGMA user_version。
- Produces:
  - `MANAGED_STORES: list[str]` = `["config/upstreams.json", "config/keys.json", "config/engines.json", "config/cloud.json", "config/security.json", "data/requests.db", "data/import_state.json", "data/import_observability.json", "data/import_packs.json"]`（存在者才备份；注释注明以仓库实际 store 名复核）。
  - `migration_pending(root: Path) -> bool` — `data/requests.db` 缺席 → False；`user_version >= SCHEMA_VERSION` → False（**含未来版本 > 的情况，永不降级**）；库打不开/损坏 → True（保守待备份）。
  - `backup_data_root(root: Path, tag: str = "pre-upgrade") -> Path` — 目标 `data/backups/<UTC 紧凑时间戳>-<tag>/` 镜像存在的 MANAGED_STORES（保持相对路径）；先写 `<final>.tmp-<pid>/` 再 `os.replace` 成目录（原子，终审 I9 同型）；返回最终目录。
  - `restore_data_root(root: Path, backup_dir: Path) -> None` — 备份内相对路径逐文件 `copy2` 回 AF 根（runbook/演练回退用）。
  - `ensure_backup(root: Path) -> Path | None` — `migration_pending` 为 True → `backup_data_root(root)`，备份失败（OSError）原样上抛使启动中止（fail-closed：无备份不迁移）；否则 None。

- [ ] **Step 1: 写失败测试**

```python
# 测试 A：tmp AF 根放旧 schema requests.db（user_version=0、4 列老表 + 1 行）→ migration_pending True
# 测试 B：backup_data_root → data/backups/ 下生成一代，含旧 db + 预置的 config/upstreams.json，
#         不含不存在的 store；目录内文件字节与源一致
# 测试 C：restore_data_root 回退 → 根下文件与备份一致
# 测试 D（Review 5）：user_version = 999 的 requests.db → migration_pending False，ensure_backup 返回 None
# 测试 E：requests.db 截断损坏 → migration_pending True 且 backup_data_root 仍完成（其余 store 有备份）
# 测试 F：server 启动钩子（HTTP 级）：旧 schema db 起网关 → 健康响应 + backups/ 出现一代 + 库已迁移
#         （PRAGMA user_version == RequestLog.SCHEMA_VERSION 且新列存在且原 1 行还在）
```

- [ ] **Step 2: 跑测试确认失败**（`python3 -m pytest tests/test_upgrade.py -v`，预期 ModuleNotFoundError）
- [ ] **Step 3: 实现 upgrade.py + server 启动钩子** — 钩子一行语义：`upgrade.ensure_backup(root)` 置于 RequestLog 初始化之前；迁移失败由既有异常路径自然中止进程，上一代备份保留（「失败保留上一完整代」）。设计裁决：交付文档「schema/SQLite 版本检查」中的 schema 侧 = `migration_pending` 的 PRAGMA user_version 判定；SQLite 库版本不另设运行时检查（CPython 自带 sqlite3 构建已含所需能力，两端一致，加入版本地板属死代码）——此裁决写入模块 docstring。
- [ ] **Step 4: 跑测试确认通过** + 全量回归（重点 test_requestlog_migration.py 原样绿）。
- [ ] **Step 5: Commit** — `git commit -m "feat(upgrade): 整代备份/恢复与迁移前置备份钩子（fail-closed）"`

### Task 6: console 导入卡域选择（配置/观测数据/已装能力包）

**Files:**
- Modify: `packages/console/src/api/af/import.ts`、`packages/console/src/features/settings/ImportCard.tsx`
- Test: Modify `packages/console/src/features/settings/SettingsPanel.import.test.tsx`、`SettingsPage.import.test.tsx`

**Interfaces:**
- Consumes: Task 4 端点契约（domain 字段、三型预览响应）。
- Produces:
  - `export type ImportDomain = "config" | "observability" | "packs"`；`previewImport(sourcePath: string, domain: ImportDomain = "config")`；`applyImport(sourcePath, overwrite, expectedFingerprint?, domain: ImportDomain = "config")`（`ApplyVerdict` 形态不变；observability/packs 的 `imported`/`skipped` 恒空数组）。
  - 新类型：`ImportObservabilityPreview`（`request_log`/`power`/`token_stats`/`partial`/`previous`，对齐 Task 1）、`ImportPacksPreview`（`packs`/`catalog_match`/`previous`，对齐 Task 3）；`ImportPreview`（config）不动。
- [ ] **Step 1: 写失败测试**（沿既有 mock-fetch 断言形态）

```tsx
// 测试 A：切到「观测数据」域输入路径预览 → 请求体含 domain:"observability"，渲染行数/时间范围/模型聚合摘要
// 测试 B：切到「已装能力包」域预览 → 渲染包清单（status 徽章）+ catalog 比对 guidance 列表
// 测试 C：domain 切换清空既有预览/裁决（I7 同型失效语义）
// 测试 D：config 域渲染与既有用例不回归（原有断言原样通过）
```

- [ ] **Step 2: 跑测试确认失败** — `cd packages/console && npm test -- --run src/features/settings`。
- [ ] **Step 3: 实现** — ImportCard 顶部三枚分段按钮（`aria-pressed`，沿用 af-packs 按钮样式）；域条件渲染：config=既有表格原样，observability=摘要表（行数/时间范围/前若干模型 token 聚合 + partial 提示），packs=包行（状态徽章）+ guidance 列表；确认按钮三域共用（observability/packs 无冲突分支，不渲染覆盖按钮）。域切换即清预览（onDomainChange 复用 onPathChange 失效逻辑）。
- [ ] **Step 4: 跑测试确认通过** + `npm run build` 成功。
- [ ] **Step 5: Commit** — `git commit -m "feat(console): 导入卡三域选择与观测/包清单预览渲染"`

### Task 7: e2e 步骤 26–28（观测域 / 包清单域 / 升级演练）

**Files:**
- Modify: `scripts/acceptance/product-e2e.sh`（step 25 之后追加；fixture 构造复用 `$IFROOT`）
- Modify: `docs/architecture/product-e2e.md` 如有步骤清单（实现时 `grep -n "step 25\|显式导入" docs/ -r` 核对，无则跳过）

**Interfaces:**
- Consumes: Tasks 4–5 的端点与启动钩子；step 25 的 `$IFROOT` 夹具与 `expect_eq`/`pass` 断言形态。
- Produces: 三段新验收步（沿用 heredoc + node 单行解析风格，**不加管道 tail**）。

- [ ] **Step 1: 写失败验收步**（此时跑 e2e 应在 26 处失败——端点 400 invalid_import_domain 尚未生效或行为缺失）

```bash
# 夹具（step 25 之后、26 之前）：IFROOT 增 request_log.db（request_log 2 行 if-model-a/if-model-b
#   + device_power_samples 1 行）+ token-stats.json（1 源 1 天）+ packs/state.json
#   （llm.stub-echo installed + vl.demo-pack failed/null-ownership，均合成脱敏）
# 26a 观测预览：domain=observability → rows==2、device_rows==1、token_stats.days==1
# 26b 未确认 apply → 400；confirmed → applied；重复 → noop；台账 data/import_observability.json 存在
# 27a 包清单预览：domain=packs → 2 包；llm.stub-echo in_af_catalog==true，vl.demo-pack==false
# 27b 包清单 apply：confirmed → applied + 台账存在 + 重复 noop
# 28 升级演练：停网关 → 以旧 schema（user_version=0，4 列老表 + 1 行）替换 AFROOT/data/requests.db
#   → 起网关 → 健康检查过 + data/backups/ 出现一代且其中旧 db 可读（sqlite3 查行数==1）
#   + 现库 PRAGMA user_version == 4 且原 1 行仍在
```

- [ ] **Step 2: 跑 e2e 确认在新步失败** — `bash scripts/acceptance/product-e2e.sh`（记录失败点为 26/27/28 预期 RED）。
- [ ] **Step 3: 修到绿**（此前任务已交付功能，本步通常只需修夹具/断言细节）。
- [ ] **Step 4: 全量 e2e 重跑确认绿 + 0.1.6 step 25 原样绿**（退出码不吞，`echo $?` 核对）。
- [ ] **Step 5: Commit** — `git commit -m "test(e2e): 步骤 26–28 观测域/包清单域导入与升级回滚演练"`

### Task 8: 版本位 0.1.8 + CHANGELOG + 收尾

**Files:**
- Modify: `packages/product/package.json`（`"version": "0.1.7"` → `"0.1.8"`）
- Modify: `CHANGELOG.md`（新增 0.1.8 行：导入第二批 + 升级回滚演练）

**Interfaces:** 无代码接口；版本位冻结次/主位。

- [ ] **Step 1: 编辑 version 与 CHANGELOG 行**（conventional 形态：`## [0.1.8] - 2026-12-XX` + 三条目：feat(import)×2、feat(upgrade)）。
- [ ] **Step 2: 全量门禁** — `python3 -m pytest packages/product/gateway/tests -q` 绿 + `cd packages/console && npm test -- --run && npm run build` 绿 + `bash scripts/acceptance/product-e2e.sh` 绿（退出码逐一核对）。
- [ ] **Step 3: Commit** — `git commit -m "chore(release): 0.1.8 版本位与 CHANGELOG"`
- [ ] **Step 4: push 分支 + 开 PR**（正文含：设计文档引用、五项 Review Focus 对照、双端验收计划——vince-pc 本端 e2e 全绿后由 Mac 端同制品复核；PR 合入与 publish 均待用户批准）。

# AtlasFabric 典配 CLI 命令与网关 HTTP API 契约

> 本文档定义 `atlasfabric preset ...` CLI 子命令族、网关原生 HTTP 管理端点（供后续实现线同步登载至 `docs/architecture/af-native-api-contract.md`）以及 `#/local` 控制台典配导入交互骨架。

---

## 1. CLI 子命令族设计（`atlasfabric preset`）

### 1.1 启动器接线方式（沿用既有零侵入直通模式）

在 `packages/product/bin/atlasfabric.cjs` 的 `main()` 中与 `init`、`config`、`tray`、`open` 保持完全同构，新增一条直通分支：

```javascript
if (cmd === 'preset') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'preset', ...raw], raw);
```

Python 侧在 `packages/product/gateway/atlasfabric_gateway/__main__.py` 分派 `_cmd_preset(rest, root)`，加载内置 `atlasinfer_presets.json`（并允许通过 `--catalog <file>` 指向外部自定义目录进行离线验证）。

### 1.2 子命令语法与约定

- **输出约定**：`--json` 时 `stdout` 仅输出合法 JSON，人类提示与警告走 `stderr`（与 `upgrade verify`、`config export` 一致）。
- **退出码**：`0` = 成功；`1` = 运行时/校验失败；`2` = 参数错误或资源规划阻塞（fail-closed）；`4` = 网关锁/CAS 冲突；`5` = 目标已存在且未传 `--overwrite`。

| 命令 | 说明 |
|---|---|
| `atlasfabric preset list [--adapter atlasinfer] [--model <model_id>] [--json]` | 列出内置分模型典配清单；标记每模型默认推荐项（`[*]`）并展示 `kv-dtype` / `C` / `ctx` / `RAM` / `SSD` 摘要 |
| `atlasfabric preset show <preset_id\|model_id> [--json]` | 查看典配完整定义、模型能力矩阵、资源估算与实测基线；支持仅传 `<model_id>` 自动解析该模型默认典配 |
| `atlasfabric preset plan <preset_id\|model_id> [--ram-gib auto\|<N>] [--vram-gib auto\|<N>] [--ssd-gib <N>] [--concurrency <C>] [--max-context <N>] [--json]` | 零副作用只读规划：探测本机 GPU/RAM（复用 `device.host_facts()`）或按显式参数计算三层配比、最终 `tuning` 键值、告警与阻塞错误 |
| `atlasfabric preset validate [--catalog <json>] [--file <tuning.conf> --model <model_id>] [--json]` | 离线校验内置或自定义目录/单文件 `.conf` 是否符合白名单、禁止键与模型能力矩阵约束 |
| `atlasfabric preset render <preset_id\|model_id> [--out <path>] [--ram-gib ...] [--ssd-gib ...] [--overwrite]` | 渲染 Layer-2 `tuning.conf`（缺省输出 stdout；带 `--out` 时走 `O_NOFOLLOW` + 原子替换写出 `0600` 常规文件） |
| `atlasfabric preset import <preset_id\|model_id> --engine-id <id> --model-path <abs> --cache-dir <abs> --device <uuid\|idx> --port <data> --admin-port <admin> [--ssd-gib <N>] [--ram-gib auto\|<N>] [--image <ref>] [--model-sha256 <hex>] [--dry-run \| --apply] [--overwrite] [--json]` | **核心导入命令**：默认 `--dry-run`（零写盘预览生成的 `tuning.conf` + `engines.json` 引擎声明）；加 `--apply` 后：(1) 校验模型路径非软链与 SHA-256 及 `/cache` 非嵌套；(2) 原子写出 `<root>/presets/engines/<engine_id>.conf`（`0600`）；(3) 建立 `0700` 持久化缓存目录；(4) 通过网关 CAS 写接口（或离线持 `gateway.lock` CAS 写 `engines.json`）完成受管引擎注册，并执行 K11 别名冲突校验 |

### 1.3 典型 CLI 使用示例（Muse vs Qwen4 各自独立典配）

```bash
# 查看内置模型典配
atlasfabric preset list

# 64 GiB RAM 工作站预演双模型三层内存配比（Muse -> 16 GiB RAM, Qwen4 -> 8 GiB RAM）
atlasfabric preset plan muse-glimmer-1.5-30b-nvfp4 --ram-gib 64
atlasfabric preset plan qwen4-35b-a3b-nvfp4 --ram-gib 64

# 一键导入 Muse Glimmer 1.5 主力典配（默认 dry-run；确认后加 --apply）
atlasfabric preset import muse-glimmer-1.5-30b-nvfp4/workstation-512k-c6-nvfp4 \
  --engine-id atlasinfer-muse \
  --model-path /home/user/models/muse-glimmer-1.5-nvfp4/Muse-Glimmer-1.5-30B-NVFP4-ninferall-v4.ninfer \
  --cache-dir /home/user/.cache/atlasinfer/muse-glimmer-1.5 \
  --device GPU-00000000-0000-0000-0000-000000000000 \
  --port 18090 --admin-port 18091 --ssd-gib 64 --apply

# 一键导入 Qwen4-35B-A3B 512K 流式典配（独立缓存目录、独立端口、单卡 exclusive 热切换）
atlasfabric preset import qwen4-35b-a3b-nvfp4/workstation-512k-c6-stream \
  --engine-id atlasinfer-qwen4 \
  --model-path /home/user/models/qwen4-35b-a3b-ninfer/qwen4-35b-a3b-nvfp4.ninfer \
  --cache-dir /home/user/.cache/atlasinfer/qwen4-35b \
  --device GPU-00000000-0000-0000-0000-000000000000 \
  --port 18092 --admin-port 18093 --ssd-gib 64 --apply
```

---

## 2. 网关原生 HTTP API 契约（拟登载至 `af-native-api-contract.md`）

> 以下 4 条端点属于 AF 原生管理面，待实现线落地时同步登载至 `docs/architecture/af-native-api-contract.md` 并通过 `tests/test_af_native_contract.py` 双向核验。

| 路径 | 方法 | 门 | 语义 | 拟议实现锚点 |
|---|---|---|---|---|
| `/admin/engines/presets` | GET | 回环绑定；no-store | 列出内置分模型典配目录（支持 `?adapter=atlasinfer&model=<model_id>` 过滤），返回 `schema_version`、`ram_sizing_policy`、`models` 与 `presets[]` | `engine_presets.list_presets`（`engine_handlers.py`） |
| `/admin/engines/presets/<preset_id>` | GET | 回环绑定；no-store | 返回单个典配详情与所属模型能力声明（`<preset_id>` 支持 URL 编码 `/` 或简写 `model_id`）；未知返回 404 `unknown_preset_id` | `engine_presets.get_preset`（`engine_handlers.py`） |
| `/admin/engines/presets/plan` | POST | `_guard_local`；no-store | 零副作用只读规划：输入 `{preset_id, host_ram_gib?, gpu_vram_gib?, disk_kv_gib?, max_concurrency?, max_context?}`（缺省自动读取 `device.host_facts()`）；返回完整三层配比、最终 `tuning`、预览 INI 文本、`warnings` 与 `blocking_errors` | `engine_presets.plan_preset`（`engine_handlers.py`） |
| `/admin/engines/presets/import` | POST | `_guard_local`；no-store | 典配导入与引擎注册：输入 `{expected_revision, preset_id, engine_id, model_path, model_sha256?, cache_dir, device, port, admin_port, image?, disk_kv_gib?, host_ram_gib?, overwrite?, dry_run?}`；前置执行资产非软链/SHA-256、`/cache` 非嵌套、三层规划与 K11 别名冲突校验；`dry_run=true` 零写盘返回预览，`dry_run=false` 原子写 `<root>/presets/engines/<engine_id>.conf`（`0600`）并 CAS 更新 `engines.json` | `engine_presets.import_preset`（`engine_handlers.py`） |

### 2.1 `POST /admin/engines/presets/import` 生成的 `engines.json` 受管声明形态

生成的条目与 `AtlasFabric 0.1.78` `engines.py` 完全兼容，无需额外字段 hack：

```json
{
  "type": "docker",
  "managed_adapter": "atlasinfer",
  "image": "atlasinfer:0.2.27-sm120a",
  "pull_policy": "never",
  "port": 18090,
  "container_port": 8080,
  "admin_port": 18091,
  "admin_container_port": 8081,
  "health_url": "/readyz",
  "models": ["muse-glimmer-1.5-30b-nvfp4"],
  "openai_native": true,
  "anthropic_native": true,
  "verify_served_model": true,
  "gpu_role": "exclusive",
  "device": { "uuid": "GPU-00000000-0000-0000-0000-000000000000" },
  "occupancy_policy": {
    "allow_desktop_gui": true,
    "max_desktop_process_mib": 2048
  },
  "assets": {
    "model": {
      "path": "/models/Muse-Glimmer-1.5-30B-NVFP4-ninferall-v4.ninfer",
      "sha256": "8233f24ad7c3e6c3572f78cb4946a2f8f8c2b12426ab5721e39ef08fc0de86da"
    }
  },
  "params": { "ctx_size": 524288 },
  "volumes": [
    {
      "host": "/home/user/.atlasfabric/presets/engines/atlasinfer-muse.conf",
      "container": "/run/atlasinfer/tuning.conf",
      "ro": true
    },
    {
      "host": "/home/user/.cache/atlasinfer/muse-glimmer-1.5",
      "container": "/cache",
      "ro": false
    }
  ],
  "env": {
    "ATLASINFER_SECRET_CONFIG": "/run/atlasinfer/tuning.conf"
  },
  "preset_meta": {
    "preset_id": "muse-glimmer-1.5-30b-nvfp4/workstation-512k-c6-nvfp4",
    "catalog_schema_version": 1,
    "engine_version": "0.2.27"
  }
}
```

### 2.2 生命周期联动建议（`readiness.py` & `engines.py`）

- 在 `readiness.py` 增加与 `prepare_atlasinfer_config_file` / `cleanup_atlasinfer_config_file` 同构的 `prepare_atlasinfer_tuning_file(root, engine_id, content)` 与 `cleanup_atlasinfer_tuning_file(root, engine_id)`（路径 `<root>/presets/engines/<engine_id>.conf`，`0700` 目录 + `0600` 常规文件 + `O_NOFOLLOW`）；
- 当受管引擎经 `PUT /admin/engines` 删除或能力包卸载完成且确认退场后，幂等清理对应的受管 `tuning.conf`（不删除用户持久化 SSD `/cache` 数据，避免丢失跨会话 KV 缓存）。

---

## 3. `#/local` 控制台导入交互示意（保持 6 工作台 IA）

不新增顶级导航，在 `#/local` 的「新建 / 导入 AtlasInfer 部署」抽屉顶部增加「模型与典配选择」步骤：

```text
[新建 AtlasInfer 本地部署]
├── ① 选择模型：  [Meta Muse Glimmer 1.5 30B NVFP4 ▾]   (或 Qwen4-35B-A3B NVFP4)
├── ② 选择典配：  [workstation-512k-c6-nvfp4 (推荐) ▾]   ← 调 GET /admin/engines/presets
├── ③ 自动资源预览（实时调 POST /admin/engines/presets/plan）：
│     GPU VRAM 预估: 29.9 / 32.0 GiB (nvfp4 VMM 6656 MiB, ~1.8M tokens)
│     Host RAM 预算: 16.0 GiB 热 KV + 0 GiB 流式 KV (峰值 ~17.4 GiB / 61 GiB, 0 Swap)
│     持久化 NVMe : [ 64 ] GiB (/home/.../.cache/atlasinfer/muse-glimmer-1.5)
│     展开查看只读 tuning.conf 预览（零凭据）
├── ④ 本地资产与端口：模型路径 (.ninfer)、缓存目录、独占 GPU、数据口/管理口
└── [预览配置 (dry-run)]   [导入并登记受管引擎]
```

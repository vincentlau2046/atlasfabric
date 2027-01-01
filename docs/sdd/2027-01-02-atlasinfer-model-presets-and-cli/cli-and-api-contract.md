# AtlasFabric 典配 CLI 命令与网关 HTTP API 契约

> 本文档定义 `atlasfabric preset ...` CLI 子命令族、网关原生 HTTP 管理端点（供后续实现线同步登载至 `docs/architecture/af-native-api-contract.md`）以及 `#/local` 控制台按模型选择独立长上下文场景的导入交互骨架。

---

## 1. CLI 子命令族设计（`atlasfabric preset`）

### 1.1 启动器接线方式（沿用既有零侵入直通模式）

在 `packages/product/bin/atlasfabric.cjs` 的 `main()` 中与 `init`、`config`、`tray`、`open` 保持完全同构，新增一条直通分支：

```javascript
if (cmd === 'preset') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'preset', ...raw], raw);
if (cmd === 'scene') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'scene', ...raw], raw);
```

> **运行期模式预设管理与场景一键启停/切换**：`atlasfabric preset save|delete`、`atlasfabric scene list|status|start|stop|switch|job` 以及 `/admin/engines/presets/custom*`、`/admin/engines/scenes/*` 完整契约、状态机与自动回滚机制详见 [scene-lifecycle-contract.md](./scene-lifecycle-contract.md)。

Python 侧在 `packages/product/gateway/atlasfabric_gateway/__main__.py` 分派 `_cmd_preset(rest, root)`，加载内置 `atlasinfer_presets.json`（支持 `--catalog <file>` 指向外部目录用于离线验证）。

### 1.2 子命令语法与约定

- **输出约定**：`--json` 时 `stdout` 仅输出合法 JSON，人类提示与警告走 `stderr`。
- **退出码**：`0` = 成功；`1` = 运行时/校验失败；`2` = 参数错误或资源规划阻塞（fail-closed）；`4` = 网关锁/CAS 冲突；`5` = 目标已存在且未传 `--overwrite`。

| 命令 | 说明 |
|---|---|
| `atlasfabric preset list [--adapter atlasinfer] [--model <model_id>] [--json]` | 按模型列出内置全长上下文典配清单（`256K / 512K / 1M`）；标记每模型默认推荐项（`[*]`） |
| `atlasfabric preset show <preset_id\|model_id> [--json]` | 查看典配完整定义、所属模型独立场景声明、能力矩阵与 5090 D 实测数据；传 `<model_id>` 自动解析该模型默认典配 |
| `atlasfabric preset plan <preset_id\|model_id> [--ram-gib auto\|<N>] [--vram-gib auto\|<N>] [--ssd-gib <N>] [--concurrency <C>] [--max-context <N>] [--json]` | 零副作用只读规划：探测本机 GPU/RAM（复用 `device.host_facts()`）或按显式参数计算三层配比、最终 `tuning`、告警与阻塞错误 |
| `atlasfabric preset validate [--catalog <json>] [--file <tuning.conf> --model <model_id>] [--json]` | 离线校验内置或自定义目录/单文件 `.conf` 是否符合白名单、禁止键、独立场景与模型能力矩阵约束 |
| `atlasfabric preset render <preset_id\|model_id> [--out <path>] [--ram-gib ...] [--ssd-gib ...] [--overwrite]` | 渲染 Layer-2 `tuning.conf`（缺省 stdout；带 `--out` 走 `O_NOFOLLOW` 原子写出 `0600` 常规文件） |
| `atlasfabric preset import <preset_id\|model_id> --engine-id <id> --model-path <abs> --cache-dir <abs> --device <uuid\|idx> --port <data> --admin-port <admin> [--ssd-gib <N>] [--ram-gib auto\|<N>] [--image <ref>] [--model-sha256 <hex>] [--dry-run \| --apply] [--overwrite] [--json]` | **核心导入命令**：默认 `--dry-run` 零写盘预览；加 `--apply` 校验模型非软链/SHA-256 及 `/cache` 非嵌套 → 原子写 `<root>/presets/engines/<engine_id>.conf`（`0600`）→ 建 `0700` 持久化目录 → CAS 更新 `engines.json` 并执行 K11 别名冲突校验 |

### 1.3 典型 CLI 使用示例（双模型各自独立长上下文典配）

```bash
# 查看内置分模型全长上下文典配（Muse 4 档 + Qwen4 4 档）
atlasfabric preset list

# 64 GiB RAM 工作站预演不同场景（Muse 1M 双路全常驻 / Qwen4 256K 12路蜂群）
atlasfabric preset plan muse-glimmer-1.5-30b-nvfp4/monorepo-1m-c2 --ram-gib 64
atlasfabric preset plan qwen4-35b-a3b-nvfp4/swarm-256k-c12 --ram-gib 64

# 一键导入 Muse Glimmer 1.5 主力典配（512K x 6, 16 GiB RAM, 64 GiB SSD）
atlasfabric preset import muse-glimmer-1.5-30b-nvfp4/workstation-512k-c6 \
  --engine-id atlasinfer-muse \
  --model-path /home/user/models/muse-glimmer-1.5-nvfp4/Muse-Glimmer-1.5-30B-NVFP4-ninferall-v4.ninfer \
  --cache-dir /home/user/.cache/atlasinfer/muse-glimmer-1.5 \
  --device GPU-00000000-0000-0000-0000-000000000000 \
  --port 18090 --admin-port 18091 --ssd-gib 64 --apply

# 一键导入 Qwen4-35B-A3B 主力典配（512K x 6, 8 GiB RAM, 64 GiB SSD，单卡 exclusive 热切换）
atlasfabric preset import qwen4-35b-a3b-nvfp4/workstation-512k-c6 \
  --engine-id atlasinfer-qwen4 \
  --model-path /home/user/models/qwen4-35b-a3b-ninfer/qwen4-35b-a3b-nvfp4.ninfer \
  --cache-dir /home/user/.cache/atlasinfer/qwen4-35b \
  --device GPU-00000000-0000-0000-0000-000000000000 \
  --port 18092 --admin-port 18093 --ssd-gib 64 --apply
```

---

## 2. 网关原生 HTTP API 契约（拟登载至 `af-native-api-contract.md`）

| 路径 | 方法 | 门 | 语义 | 拟议实现锚点 |
|---|---|---|---|---|
| `/admin/engines/presets` | GET | 回环绑定；no-store | 列出内置分模型典配目录（支持 `?adapter=atlasinfer&model=<model_id>`），返回 `schema_version`、`ram_sizing_policy`、`models`（含各模型独立 `scenarios`）与 `presets[]` | `engine_presets.list_presets`（`engine_handlers.py`） |
| `/admin/engines/presets/<preset_id>` | GET | 回环绑定；no-store | 返回单个典配详情与所属模型独立场景/能力声明；未知返回 404 `unknown_preset_id` | `engine_presets.get_preset`（`engine_handlers.py`） |
| `/admin/engines/presets/plan` | POST | `_guard_local`；no-store | 零副作用只读规划：输入 `{preset_id, host_ram_gib?, gpu_vram_gib?, disk_kv_gib?, max_concurrency?, max_context?}`（缺省读 `device.host_facts()`）；返回三层配比、最终 `tuning`、预览 INI、`warnings` 与 `blocking_errors` | `engine_presets.plan_preset`（`engine_handlers.py`） |
| `/admin/engines/presets/import` | POST | `_guard_local`；no-store | 典配导入与引擎注册：输入 `{expected_revision, preset_id, engine_id, model_path, model_sha256?, cache_dir, device, port, admin_port, image?, disk_kv_gib?, host_ram_gib?, overwrite?, dry_run?}`；执行资产非软链/SHA-256、`/cache` 非嵌套、三层规划与 K11 别名冲突校验；`dry_run=false` 时原子写 `<root>/presets/engines/<engine_id>.conf`（`0600`）并 CAS 更新 `engines.json` | `engine_presets.import_preset`（`engine_handlers.py`） |

### 2.1 `POST /admin/engines/presets/import` 生成的 `engines.json` 受管声明形态

完全兼容 `AtlasFabric 0.1.78` 既有 `engines.py` 容器发射管线：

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
    "preset_id": "muse-glimmer-1.5-30b-nvfp4/workstation-512k-c6",
    "scenario": "muse_workstation_512k_c6",
    "catalog_schema_version": 1,
    "engine_version": "0.2.27"
  }
}
```

### 2.2 `#/local` 控制台按模型联动抽屉示意（保持 6 工作台 IA）

```text
[新建 AtlasInfer 本地部署]
├── ① 选择模型：  [Meta Muse Glimmer 1.5 30B NVFP4 ▾]  （切换模型即刷新该模型专属场景列表）
├── ② 选择该模型独立长上下文场景：
│     Muse  → swarm-256k-c16 | workstation-512k-c6 (推荐) | workstation-512k-c8 | monorepo-1m-c2
│     Qwen4 → swarm-256k-c12 | workstation-512k-c4 | workstation-512k-c6 (推荐) | monorepo-1m-c2
├── ③ 实时资源预算卡片（POST /admin/engines/presets/plan）：
│     GPU VRAM / 流式 RAM / 热 KV RAM / 64 GiB 持久化 NVMe + 只读 tuning.conf 预览
├── ④ 本地资产路径、缓存目录、独占 GPU 与双回环端口
└── [预览配置 (dry-run)]   [导入并登记受管引擎]
```

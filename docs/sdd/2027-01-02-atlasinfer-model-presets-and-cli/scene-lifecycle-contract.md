# AtlasFabric 模式预设与场景一键启停 / 原子切换契约

> **文档定位**：承接已合入的 [PR #270](./requirements.md)（分模型全长上下文典配目录与静态导入），补齐运行期 **模式预设管理（内置 + 用户自定义模式）** 与 **场景一键启动 / 一键停止 / 一键原子切换（同模型切模式 & 跨模型独占热切换 + 失败自动回滚）** 的完整状态机、CLI 命令、网关 HTTP API 与 `#/local` 控制台交互契约。
>
> **基线**：`origin/main@0857362`（`v0.1.78` + PR #270 已合入）。本契约严格复用既有 P1 `host_leases.py` / `reclaim_txn.py` / `launch_txn.py` 与 P2 `0600` 只读 `serve.conf` / `tuning.conf` 安全基线，不引入旁路容器杀伤或无证释租。

---

## 1. 核心领域模型：模型 × 模式预设 = 可执行场景

| 概念 | 标识形式 | 职责与持久归属 |
|---|---|---|
| **受管引擎（模型实例）** | `engine_id`（如 `atlasinfer-muse`、`atlasinfer-qwen4`） | 持有模型资产路径与 SHA-256、独立 `0700` 持久化 NVMe `/cache` 目录、双回环端口、独占 GPU UUID、`occupancy_policy` 与本地固定镜像 |
| **模式预设（Mode Preset）** | `preset_id`（内置 `<model_id>/<preset_name>` 或用户自定义 `custom:<model_id>/<name>`） | 描述该模型在某一长上下文工作负载下的完整 Layer-2 `tuning.conf` 参数与三层内存策略；**每个模型独立维护自己的模式集合**（Muse 4 档 vs Qwen4 4 档，外加用户保存的自定义模式） |
| **场景（Scene）** | `scene_id` = `<engine_id>@<mode_name>`（当某模型仅绑定单一引擎时支持简写 `<preset_id>`） | 一次可一键启停/切换的具象运行目标，例如 `atlasinfer-muse@monorepo-1m-c2` 或 `atlasinfer-qwen4@swarm-256k-c12` |

### 1.1 `engines.json` 增量字段（100% 向后兼容存量条目）

在已有的 `preset_meta` 对象内增量登记模式绑定与运行态防漂移字段：

```json
"preset_meta": {
  "active_preset_id": "muse-glimmer-1.5-30b-nvfp4/workstation-512k-c6",
  "last_verified_preset_id": "muse-glimmer-1.5-30b-nvfp4/workstation-512k-c6",
  "preset_fingerprint": "<sha256-of-rendered-tuning-conf>",
  "available_presets": [
    "muse-glimmer-1.5-30b-nvfp4/swarm-256k-c16",
    "muse-glimmer-1.5-30b-nvfp4/workstation-512k-c6",
    "muse-glimmer-1.5-30b-nvfp4/workstation-512k-c8",
    "muse-glimmer-1.5-30b-nvfp4/monorepo-1m-c2"
  ],
  "catalog_schema_version": 1,
  "engine_version": "0.2.27"
}
```

- **容器标签防漂移**：发射容器时追加只读标签 `--label af.preset_id=<active_preset_id>` 与 `--label af.preset_fingerprint=<sha256>`，从而在 `GET /admin/engines/scenes/status` 中零猜测判别 `declared_preset_id == running_preset_id`（无漂移）还是 `drift: true`（配置已改但尚未重启切换生效）。

### 1.2 用户自定义模式预设（Mode Presets Save / Delete）

- 存储路径：`<root>/presets/custom/<model_id>/<name>.json`（目录 `0700`，文件 `0600`，`O_NOFOLLOW` 原子写）；
- 创建/更新时必须通过与内置典配**完全同一套**校验器：`allowed_tuning_keys` 白名单、`forbidden_keys` 黑名单、所属模型能力互斥矩阵（含 Muse `BS>8 ⇒ spec=none`）、三层 RAM 零 Swap 规划校验；
- 禁止覆盖内置 `preset_id`，自定义条目统一以 `custom:<model_id>/<name>` 命名并在删除时检查是否正被某个受管引擎 `active_preset_id` 引用（被引用则 `409 preset_in_use`）。

---

## 2. 场景一键启停与原子切换状态机

### 2.1 三大原子动作语义

| 动作 | 触发目标 | 同 GPU 冲突处置 | 持久化 `/cache` 保护 |
|---|---|---|---|
| **① 一键启动（`start`）** | `<scene_id>` 或 `<engine_id>` | 若自身已以相同 `preset_fingerprint` 运行 → 幂等 `200 already_running`；若同 GPU 已被**另一受管引擎**占用 → 缺省 fail-closed `409 gpu_occupied_by_engine`（带 `holder_engine_id` / `holder_scene_id`），绝不静默杀他机；若显式调用 `switch` 或传 `allow_preempt_managed: true` 则走原子切换 | 完整保留 |
| **② 一键停止（`stop`）** | `<engine_id>` 或 `--active` / `--gpu <uuid>` | 优雅排空 + `docker stop -t 90` + P1 `managed_reclaim` 强核退出与租约释放；未证实释放则返 `409 pending_reclaim` 不吞失败 | **严禁删除 `/cache/spill` 与 `tuning.conf`**（保证下次重启秒级复用 64 GiB SSD KV） |
| **③ 一键切换（`switch`）** | 任意目标 `<scene_id>`（支持**同模型切模式**与**跨模型切场景**） | 显式授权排空并优雅停止同 GPU 上的当前受管持有者（绝不强杀外部非受管进程，外部进程仍服从 `occupancy_policy`） | 源与目标各自独立 `/cache` 子目录均完整保留 |

### 2.2 原子切换事务状态机（同模型 & 跨模型统一编排）

```text
preflight
  ├── 失败（参数非法 / RAM不足 / 资产SHA错 / 外部非受管占卡 / 同GPU已有在途切换任务409）
  │     → failed（零副作用，当前运行场景不受任何影响）
  ↓ 通过
draining_source → releasing_lease
  ├── 仅当存在运行中源容器时执行：docker stop -t 90 + P1 managed_reclaim 核实退出与 GPU 租约释放
  ├── 释租未证实 → failed (reason=pending_reclaim，绝不越权强启目标容器)
  ↓ 租约已空
applying_preset
  ├── 备份源状态快照（旧 tuning.conf 字节 + 旧 engines.json preset_meta）
  ├── 原子写目标 <root>/presets/engines/<target_engine_id>.conf（O_NOFOLLOW + fsync + 0600）
  ├── 建目标独立 0700 /cache 目录（如启用 disk-kv-gib > 0 且核验非嵌套）
  └── CAS 更新 engines.json（params.ctx_size、preset_meta.active_preset_id、preset_fingerprint）
  ↓ 落盘完成
starting_target → verifying_ready
  ├── 复用既有 engines.py 加固发射管线启动目标容器（带 af.preset_id / af.preset_fingerprint 标签）
  ├── 轮询 GET :data/readyz == 200 + GET :data/v1/models 匹配 + P4 :admin/v1/status 核验
  │     （校验 runtime_state==L0_ACTIVE、max_context/max_concurrency/kv_dtype 一致、swap_delta_mib==0）
  ├── 成功 → committed（更新 last_verified_preset_id = target_preset_id）
  └── 失败（启动报错/OOM/超时）：
        ├── auto_rollback == false → failed（保留现场与失败日志供诊断）
        └── auto_rollback == true（默认）→ rolling_back：
              • 同模型切模式：原子还原旧 tuning.conf 与 engines.json，拉回 last_verified_preset_id
              • 跨模型切场景：还原目标 engines.json 备份，重新拉起原 source_engine_id
              • 回滚重启通过 /readyz → rolled_back（附原始失败原因）
              • 回滚重启亦失败 → rollback_failed（显式留证，不静默吞错）
```

### 2.3 异步任务账本、单飞互斥与幂等性

- **为什么必须异步化**：单卡 RTX 5090 D 实测冷启约 `16–25 s`、跨模型热切换约 `48.1 s`，同步 HTTP 易受代理或浏览器超时截断。
- **异步任务落盘**：`POST /admin/engines/scenes/{start,stop,switch}` 立即在持锁预检通过后写入 `<root>/scene-jobs/job-<16hex>.json`（`0600`，与 `upgrade-jobs/` 同构）并返回 **`202 Accepted`**（含 `job_id` 与初始阶段）；同时支持 `?wait=true&timeout_s=<N>` 供 CLI/脚本单次阻塞等待终态。
- **同 GPU 单飞互斥**：同一 GPU UUID 上存在非终态 `scene-job` 时，新请求立即返回 **`409 scene_transition_in_progress`**（携带在途 `job_id` 与阶段），从结构上杜绝并发启停争抢 GPU 租约。
- **幂等键（`request_id`）**：同 `request_id` 在 15 分钟内重复提交复用原 `job_id`（载荷不同返 `409 idempotency_conflict`），防前端双击或断网重试触发双重启。

---

## 3. CLI 命令契约（`atlasfabric scene` + `atlasfabric preset save`）

### 3.1 启动器直通接线（`packages/product/bin/atlasfabric.cjs`）

与 `preset` / `config` / `init` / `tray` / `open` 保持完全同构，仅增一条直通：

```javascript
if (cmd === 'scene') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'scene', ...raw], raw);
```

### 3.2 子命令清单与退出码

- **退出码**：`0` = 成功 / 已就绪；`1` = 执行失败（或已回滚）；`2` = 参数错误 / 预检阻塞；`3` = 超时或回滚失败需人工复核；`4` = 并发切换冲突 / GPU 已被他引擎占用（`409`）。
- **流分离约定**：`--json` 时仅 `stdout` 输出终态 JSON，阶段进度（`[1/5] 预检 → [2/5] 优雅停机 → ...`）一律输出至 `stderr`。

| 命令 | 说明 |
|---|---|
| `atlasfabric scene list [--model <id>] [--json]` | 列出所有已注册引擎的可执行场景（`<engine_id>@<mode>`），标出当前活跃运行项 `[*]`、已声明但未生效漂移项 `[!]` 及 VRAM/RAM/SSD 摘要 |
| `atlasfabric scene status [--gpu <uuid>] [--json]` | 展示每张 GPU 当前运行场景、`declared_preset_id` vs `running_preset_id`、P4 诊断状态、已用显存与在途切换任务 |
| `atlasfabric scene start <scene_or_preset> [--wait \| --no-wait] [--timeout 120] [--json]` | **一键启动场景**（若目标已以相同模式运行则幂等返回 `already_running`；默认 `--wait` 阻塞至 `/readyz` 就绪） |
| `atlasfabric scene stop [<engine_id> \| --active] [--timeout 90] [--json]` | **一键停止场景**（优雅 `-t 90` 停机并核实 P1 GPU 租约释放；保留 64 GiB SSD 缓存） |
| `atlasfabric scene switch <scene_or_preset> [--no-rollback] [--timeout 150] [--wait \| --no-wait] [--json]` | **一键切换场景**（自动识别同模型切模式 vs 跨模型独占热切换，默认开启失败自动回滚） |
| `atlasfabric scene job <job_id \| --latest> [--json]` | 断线续查切换任务状态（离线读取 `<root>/scene-jobs/` 或直查运行中网关） |
| `atlasfabric preset save <model_id>/<custom_name> --from <base_preset> [--concurrency N] [--max-context N] [--ram-gib N] [--ssd-gib N] [--set key=val ...] [--json]` | 基于既有典配派生并保存**用户自定义模式预设**（强制走完整白名单 + 能力矩阵 + 零 Swap 校验） |
| `atlasfabric preset delete custom:<model_id>/<custom_name> [--json]` | 删除未被活跃引用的用户自定义模式预设 |

### 3.3 高频日常命令示例

```bash
# 查看当前 GPU 运行场景与可一键切换的场景表
atlasfabric scene status
atlasfabric scene list

# 同模型一键切换模式：Muse 主力 512K×6 → Muse 1M×2 整仓深度重构（~20s，保留 64 GiB SSD 缓存）
atlasfabric scene switch atlasinfer-muse@monorepo-1m-c2

# 跨模型一键热切换：Muse 1M×2 → Qwen4 512K×6（~48s，自动排空释租并核验就绪，失败自动回滚回 Muse）
atlasfabric scene switch atlasinfer-qwen4@workstation-512k-c6

# 切换到 Muse 256K×16 多 Agent 蜂群并发模式
atlasfabric scene switch atlasinfer-muse@swarm-256k-c16

# 一键停止当前活跃场景释放 32 GB 显存（保留所有 64 GiB 持久化 KV）
atlasfabric scene stop --active

# 保存一个自定义模式预设（例如 Muse 512K×4 + 7168 MiB VMM 池）并一键切换生效
atlasfabric preset save muse-glimmer-1.5-30b-nvfp4/deep-512k-c4 \
  --from muse-glimmer-1.5-30b-nvfp4/workstation-512k-c6 \
  --concurrency 4 --set kv-page-budget=7168
atlasfabric scene switch atlasinfer-muse@custom:deep-512k-c4
```

---

## 4. 网关原生 HTTP API 契约（拟登载至 `af-native-api-contract.md`）

| 路径 | 方法 | 门 | 语义 | 拟议实现锚点 |
|---|---|---|---|---|
| `/admin/engines/presets/custom` | GET+POST | GET=回环绑定 no-store；POST=`_guard_local` no-store | 列出或保存用户自定义模式预设（`custom:<model_id>/<name>`），强检白名单/禁止键/模型能力矩阵/零 Swap | `engine_presets.custom_presets`（`engine_handlers.py`） |
| `/admin/engines/presets/custom/<id>` | DELETE | `_guard_local`；no-store | 删除指定自定义模式预设；正被某引擎引用时返 `409 preset_in_use` | `engine_presets.delete_custom_preset`（`engine_handlers.py`） |
| `/admin/engines/scenes/status` | GET | 回环绑定；no-store | 返回每张 GPU 活跃场景、所有已注册引擎的可切换模式列表、`declared` vs `running` 漂移标记与最近切换任务 | `scene_ops.scenes_status`（`engine_handlers.py`） |
| `/admin/engines/scenes/start` | POST | `_guard_local`；no-store | 一键启动场景（`{scene_id\|preset_id, engine_id?, request_id?, wait?, timeout_s?}`）；同模式已运行返 `200 already_running`；他引擎占卡返 `409 gpu_occupied_by_engine`；正常受理返 `202`（或 `wait=true` 返终态） | `scene_ops.start_scene`（`engine_handlers.py`） |
| `/admin/engines/scenes/stop` | POST | `_guard_local`；no-store | 一键优雅停止场景（`{engine_id? \| active?: true, gpu_uuid?, timeout_s?, request_id?, wait?}`）；经 P1 `managed_reclaim` 证实退出与释租，保留 `/cache` | `scene_ops.stop_scene`（`engine_handlers.py`） |
| `/admin/engines/scenes/switch` | POST | `_guard_local`；no-store | 一键原子切换场景（`{target_scene_id\|target_preset_id, target_engine_id?, auto_rollback?: true, drain_timeout_s?: 90, expected_revision?, request_id?, wait?, timeout_s?}`）；同 GPU 单飞互斥 `409 scene_transition_in_progress` | `scene_ops.switch_scene`（`engine_handlers.py`） |
| `/admin/engines/scenes/jobs/<job_id>` | GET | 回环绑定；no-store | 查询单次启停/切换任务实时阶段（`preflight`/`draining_source`/`releasing_lease`/`applying_preset`/`starting_target`/`verifying_ready`/`rolling_back`/`committed`/`rolled_back`/`failed`/`rollback_failed`）与耗时明细；未知 404 | `scene_ops.scene_job_snapshot`（`engine_handlers.py`） |

---

## 5. `#/local` 控制台「一键场景启停与切换」交互设计（保持 6 工作台 IA）

不新增第 7 个侧栏工作台，在 `#/local` 顶部「宿主硬件态势条」下方增加 **「场景快捷控制栏」**：

```text
#/local（本地推理工作台）
├── 顶部：宿主硬件态势条（RTX 5090 D 32 GB | 29.9/32.6 GiB | 61 GiB RAM | P0 正常）
├── 场景快捷控制栏（Scene Switcher Bar）：
│   ├── 当前在线：● Muse 1.5 · workstation-512k-c6（512K×6 | 16G RAM | 64G SSD）  [一键停止]
│   ├── Muse 1.5 模式预设：
│   │     [256K×16 蜂群]  [● 512K×6 主力]  [512K×8 高并发]  [1M×2 整仓]  [+ 保存自定义模式]
│   └── Qwen4-35B 模式预设：
│         [256K×12 蜂群]  [512K×4 大缓存]  [512K×6 主力]    [1M×2 整仓]  [+ 保存自定义模式]
│
│   （点击任意非活跃模式胶囊 → 弹出轻量切换确认框）：
│     ┌─────────────────────────────────────────────────────────────────┐
│     │ 切换场景：Muse 512K×6  →  Qwen4-35B · monorepo-1m-c2           │
│     │ 类型：跨模型独占热切换（预计 ~45s，自动排空停止当前 Muse）        │
│     │ 资源：VRAM 28.9/32 GiB（余 3.25G）· 流式 16.4G + 热 KV 16G RAM  │
│     │ 缓存：双模型各自的 64 GiB NVMe SSD 持久化缓存均完整保留          │
│     │ ☑ 若新场景启动失败自动回滚恢复当前场景                           │
│     │                        [取消]          [一键切换并启动]          │
│     └─────────────────────────────────────────────────────────────────┘
│
│   （执行中内联阶段进度条，轮询 GET /admin/engines/scenes/jobs/<job_id>）：
│     [✓ 预检] → [✓ 排空停机] → [✓ 释放GPU租约] → [● 写入0600典配 & 启动就绪...] → [待核验]
└── 下方：既有受管引擎详情与 P4 诊断卡片（展示 declared_preset_id / running_preset_id 与零漂移徽标）
```

# AtlasInfer 分模型全长上下文典配配置规范（`schema_version: 1`）

> 本文档为 [requirements.md](./requirements.md) 的规范性配置标准，面向单卡端侧 **长上下文 Coding Agent（`256K / 512K / 1M`）**，明确**每个模型独立设置场景**、三层配置优先级、白名单/黑名单、能力互斥校验及三层内存（VRAM : RAM : SSD）确定性规划算法。与 `AtlasInfer` 仓 `docs/atlasinfer-model-presets-spec.md` 保持单一事实源同步。

---

## 1. 三层配置优先级与安全边界

在 AtlasFabric 受管 AtlasInfer 容器（`atlasinfer:0.2.27-sm120a` 及后续 `0.2.x`）内，配置按严格优先级自低向高合并：

```text
Layer 1 (最低) : atlasinfer-serve --profile <name>（内置模型族基线与跨格式外部 PLE 自动发现）
       ↓ 覆盖
Layer 2 (典配) : ATLASINFER_SECRET_CONFIG=/run/atlasinfer/tuning.conf（0600 只读挂载，承载该模型所选长上下文场景）
       ↓ 覆盖
Layer 3 (最高) : --config /run/af-secrets/serve.conf + 显式 CLI（AtlasFabric 受管回环端口、model-id、随机 64-hex admin-token）
```

### 1.1 允许键白名单（`allowed_tuning_keys`）

`profile`、`max-concurrency`、`max-context`、`prefill-chunk`、`kv-dtype`、`kv-page-budget`、`kv-resident`、`qsa-indexer-dtype`、`host-cache-mib`、`host-cache-max-mib`、`host-cache-reserve-mib`、`disk-kv-path`、`disk-kv-gib`、`disk-kv-restore`、`disk-kv-async`、`disk-kv-write-mib-s`、`think-stitch`、`spec`、`draft-tokens`、`lookup-ngram`、`nvfp4-w4a16`、`draft-gemv-order`、`qwen4-fixed-rows`、`resting-state-codec`、`tier-planner`、`host-weight-policy`、`vision`、`vision-residency`、`recover-invariant-failures`。

### 1.2 禁止键黑名单（`forbidden_keys`，出现即 fail-closed 拒绝）

`admin-token`、`api-key`、`host`、`port`、`admin-host`、`admin-port`、`model`、`models-dir`、`models-preset`、`tls-cert`、`tls-key`。

### 1.3 内置长上下文与独立场景约束

- **禁止内置短序列典配**：`catalog.min_builtin_context_tokens = 262144`（256K），所有内置典配强制满足 `max-context >= 262144`（覆盖 `256K / 512K / 1M`）。
- **分模型独立场景**：每个模型在 `models.<model_id>.scenarios` 中定义自己独立的场景表；校验器强检 `preset.scenario ∈ models[preset.model_id].scenarios`，不允许跨模型复用场景键。
- **文件安全落盘**：`O_NOFOLLOW` 拒跟符号链接 + 临时文件 `fsync` + 原子 `os.replace` + `lstat` 核验常规文件且权限为 `0600`；受管路径 `<root>/presets/engines/<engine_id>.conf`（目录 `0700`）。

---

## 2. 分模型能力互斥校验矩阵

| 能力 / 约束 | Muse Glimmer 1.5 (`MuseGlimmerForCausalLM`) | Qwen4-35B-A3B (`Qwen4ExpForCausalLM`) | 越界错误码 |
|---|---:|---:|---|
| `kv-page-budget`（CUDA VMM 池化） | **允许** | **禁止** | `unsupported_model_capability` |
| `kv-resident`（主机流式稀疏 KV） | **禁止** | **允许**（`auto` 或整数） | `unsupported_model_capability` |
| `qsa-indexer-dtype`（QSA 索引器压缩） | **禁止** | **允许**（推荐 `int8`） | `unsupported_model_capability` |
| `dflash2_max_concurrency` (`BS > 8`) | 强检 `spec = none` | 不适用 | `unsupported_model_capability` |
| `prefill-chunk` | 须为 `≥128` 且 `128` 的倍数（`1M×2` 用 `512` 省 `1 GiB` `mask_full`） | 须为 `≥128` 且 `128` 的倍数 | `invalid_preset_schema` |
| `certified_kv_dtypes` | `nvfp4`, `int8`, `k8v4`, `bf16` | `rk8v4`, `int8`, `bf16` | `uncertified_kv_dtype` |
| `external_ple_required` | `false`（单文件 v4） | `true`（同目录外置 BF16 PLE，自动发现） | 启动前预检提示 |

---

## 3. 端侧三层内存（VRAM : RAM : SSD）确定性规划算法与 8 档实测表

给定目标典配 `P`（所属模型 `M`、独立场景 `M.scenarios[P.scenario]`）、宿主机物理内存 `RAM_total` 与 GPU 显存 `VRAM_total`：

```text
RAM_os_desktop       = 12288 MiB   (12 GiB：桌面/IDE/多路 Coding Agent 进程)
RAM_runtime_headroom =  4096 MiB   ( 4 GiB：引擎运行期与 Cgroup 裕度)
RAM_streamed_kv      = P.resources.ram_streamed_kv_mib   (Muse=0; Qwen4 2.1M=16725; Qwen4 3.15M=25088)
R_safe_ceiling       = floor((RAM_total - RAM_os_desktop - RAM_streamed_kv - RAM_runtime_headroom) * 0.85 / 1024) * 1024
R_workload_demand    = max(2048, floor((vram_kv_mib * M.scenarios[P.scenario].vram_kv_multiplier) / 1024) * 1024)
R_hot_kv             = clamp(min(R_safe_ceiling, R_workload_demand), 2048, P.resources.max_host_cache_mib)
```

若 `R_safe_ceiling < 2048 MiB`（例如 32 GiB RAM 宿主机尝试导入 Qwen4 `512K×6`），必须 **fail-closed 拒绝**（`insufficient_host_ram`），保护零 Swap 不变量。

### 3.1 RTX 5090 D 32 GB / 61 GiB RAM 实测标定总表（8/8 全部 `0 Swap`、`P0=ok`、`INFER=OK`）

| 模型 | `preset_id` | 独立场景 | `ctx × BS` | 实测 VRAM（余量） | 流式 RAM | 热 RAM | 持久化 SSD | 备注 |
|---|---|---|---|---:|---:|---:|---:|---|
| Muse 1.5 | `muse.../swarm-256k-c16` | `muse_swarm_256k_c16` | `256K × 16` | `29,680 MiB` (`2,488`) | `0` | `16 GiB` | `64 GiB` | `spec=none`, `kv-page-budget=8192` (~2.29M) |
| Muse 1.5 | **`muse.../workstation-512k-c6`** ★ | `muse_workstation_512k_c6` | `512K × 6` | `29,927 MiB` (`2,260`) | `0` | `16 GiB` | `64 GiB` | DFlash2-7, `6656 MiB` VMM, **1,692 题认证** |
| Muse 1.5 | `muse.../workstation-512k-c8` | `muse_workstation_512k_c8` | `512K × 8` | `30,082 MiB` (`2,087`) | `0` | `16 GiB` | `64 GiB` | DFlash2-7 上限, `6144 MiB` VMM (~1.72M) |
| Muse 1.5 | `muse.../monorepo-1m-c2` | `muse_monorepo_1m_c2` | `1M × 2` | `29,155 MiB` (`3,014`) | `0` | `16 GiB` | `64 GiB` | `prefill-chunk=512`, `7680 MiB` VMM (**双路全常驻**) |
| Qwen4-35B | `qwen4.../swarm-256k-c12` | `qwen4_swarm_256k_c12` | `256K × 12` | `30,610 MiB` (`1,559`) | `24.5 GiB` | `8 GiB` | `64 GiB` | `kv-resident=2048` (3.15M, 实测 0 Swap 上限) |
| Qwen4-35B | `qwen4.../workstation-512k-c4` | `qwen4_workstation_512k_c4` | `512K × 4` | `28,923 MiB` (`3,246`) | `16.4 GiB` | `16 GiB` | `64 GiB` | `kv-resident=auto` (2.10M, 大热缓存档) |
| Qwen4-35B | **`qwen4.../workstation-512k-c6`** ★ | `qwen4_workstation_512k_c6` | `512K × 6` | `30,968 MiB` (`1,639`) | `24.5 GiB` | `8 GiB` | `64 GiB` | `kv-resident=auto` (3.15M, 主力默认) |
| Qwen4-35B | `qwen4.../monorepo-1m-c2` | `qwen4_monorepo_1m_c2` | `1M × 2` | `28,919 MiB` (`3,250`) | `16.4 GiB` | `16 GiB` | `64 GiB` | `kv-resident=auto` (2.10M, 百万上下文双路) |

---

## 4. 标准化错误码（CLI 与 API 统一）

| 错误码 | HTTP 状态码 | 触发场景 |
|---|---:|---|
| `invalid_preset_schema` | 400 | 典配文件/目录损坏、重复键、换行符、`prefill-chunk` 非 128 倍数或未知 `schema_version` |
| `unknown_preset_id` | 404 | 指定的 `preset_id` 或 `model_id` 不存在 |
| `unknown_model_scenario` | 400 | 典配引用的 `scenario` 不属于自身模型的 `models.<model_id>.scenarios` |
| `forbidden_tuning_key` | 400 | Layer-2 `tuning` 出现 `forbidden_keys`（如 `admin-token`、`port`） |
| `unknown_tuning_key` | 400 | Layer-2 `tuning` 出现未登记白名单键 |
| `unsupported_model_capability` | 422 | 跨模型混配不兼容参数，或 Muse `BS>8` 未设 `spec=none` |
| `uncertified_kv_dtype` | 422 | 指定 `kv-dtype` 不在目标模型已认证集合内 |
| `insufficient_host_ram` | 422 | 宿主机内存无法满足零 Swap 安全上限（`R_safe_ceiling < 2048 MiB`） |
| `insufficient_gpu_vram` | 422 | 目标 GPU 显存低于典配 `min_vram_gib` |
| `symlink_target_rejected` | 400 | 目标 `tuning.conf` 路径为符号链接或 `0600` 权限核验失败 |
| `cache_dir_nested_with_model` | 422 | 持久化 `/cache` 目录与只读模型目录存在嵌套关系 |
| `alias_conflict` / `revision_conflict` | 409 | K11 别名冲突或 `engines.json` CAS `expected_revision` 冲突 |

# AtlasInfer 分模型典配配置规范（`schema_version: 1`）

> 本文档为 [requirements.md](./requirements.md) 的规范性配置标准，定义内置典配目录 Schema、模型能力隔离约束、三层内存（VRAM : RAM : SSD）配比算法、Layer-2 `tuning.conf` 渲染与安全校验规则。与 `AtlasInfer` 仓 [`docs/atlasinfer-model-presets-spec.md`](https://github.com/vincentlau2046/AtlasInfer/blob/main/docs/atlasinfer-model-presets-spec.md) 保持单一事实源同步。

---

## 1. 三层配置优先级与安全边界

在 AtlasFabric 受管 AtlasInfer 容器（`atlasinfer:0.2.27-sm120a` 及后续 `0.2.x`）内，配置按严格优先级自低向高合并：

```text
Layer 1 (最低) : atlasinfer-serve --profile <name>（内置模型族默认与外部 PLE 自动发现）
       ↓ 覆盖
Layer 2 (典配) : ATLASINFER_SECRET_CONFIG=/run/atlasinfer/tuning.conf（0600 只读挂载，承载分模型典配）
       ↓ 覆盖
Layer 3 (最高) : --config /run/af-secrets/serve.conf + 显式 CLI（AtlasFabric 受管端口、model-id、随机 64-hex admin-token）
```

### 1.1 允许键白名单（`allowed_tuning_keys`，Layer 2 仅限以下键）

`profile`、`max-concurrency`、`max-context`、`kv-dtype`、`kv-page-budget`、`kv-resident`、`qsa-indexer-dtype`、`host-cache-mib`、`host-cache-max-mib`、`host-cache-reserve-mib`、`disk-kv-path`、`disk-kv-gib`、`disk-kv-restore`、`disk-kv-async`、`disk-kv-write-mib-s`、`think-stitch`、`spec`、`draft-tokens`、`lookup-ngram`、`nvfp4-w4a16`、`draft-gemv-order`、`qwen4-fixed-rows`、`resting-state-codec`、`tier-planner`、`host-weight-policy`、`vision`、`vision-residency`、`recover-invariant-failures`。

### 1.2 禁止键黑名单（`forbidden_keys`，出现即 fail-closed 拒绝）

`admin-token`、`api-key`、`host`、`port`、`admin-host`、`admin-port`、`model`、`models-dir`、`models-preset`、`tls-cert`、`tls-key`。

> **安全原则**：典配文件永远不得包含任何凭据、监听地址或模型路径；文件内键与值严禁含换行符（`\n`/`\r`），拒绝重复键，拒绝符号链接（`O_NOFOLLOW`），落盘权限恒定 `0600`（常规文件），受管存放路径建议为 `<root>/presets/engines/<engine_id>.conf`（目录 `0700`）。

---

## 2. 分模型能力隔离矩阵（禁止跨模型混配）

| 能力旗标 | Muse Glimmer 1.5 (`MuseGlimmerForCausalLM`) | Qwen4-35B-A3B (`Qwen4ExpForCausalLM`) | 越界校验错误码 |
|---|---:|---:|---|
| `supports_kv_page_budget` (`kv-page-budget`) | **允许**（CUDA VMM 池化） | **禁止** | `unsupported_model_capability` |
| `supports_kv_resident_streaming` (`kv-resident`) | **禁止** | **允许**（流式稀疏 KV） | `unsupported_model_capability` |
| `supports_qsa_indexer_dtype` (`qsa-indexer-dtype`) | **禁止** | **允许**（`int8` 省 ~940 MiB VRAM） | `unsupported_model_capability` |
| `supports_dflash2` (`draft-gemv-order`) | **允许**（且要求 `max-concurrency = 1`） | **禁止** | `unsupported_model_capability` |
| `supports_mtp` | **禁止** | **允许** | `unsupported_model_capability` |
| `supports_nvfp4_w4a16` (`nvfp4-w4a16`) | **允许** | **禁止** | `unsupported_model_capability` |
| `supports_qwen4_fixed_rows` (`qwen4-fixed-rows`) | **禁止** | **允许** | `unsupported_model_capability` |
| `certified_kv_dtypes` | `nvfp4`, `int8`, `k8v4`, `bf16` | `rk8v4`, `int8`, `bf16` | `uncertified_kv_dtype` |
| `external_ple_required` | `false`（单文件 v4） | `true`（同目录外置 BF16 PLE，自动发现） | 启动前预检提示 |

---

## 3. 端侧三层内存（VRAM : RAM : SSD）确定性规划算法

给定目标典配 `P`、宿主机总内存 `RAM_total`（单位 MiB，自动检测 `/proc/meminfo` 或显式 `--ram-gib`）与 GPU 显存 `VRAM_total`：

1. **显存下限门禁**：若 `VRAM_total < P.resources.min_vram_gib`，返回阻塞错误 `insufficient_gpu_vram`。
2. **安全内存上限（零 Swap 不变量）**：
   ```text
   RAM_os_desktop       = 12288 MiB   (12 GiB：桌面/IDE/多路 Agent 进程)
   RAM_runtime_headroom =  4096 MiB   ( 4 GiB：引擎运行期、CUDA 上下文与 Cgroup 裕度)
   RAM_streamed_kv      = P.resources.ram_streamed_kv_mib   (Muse=0; Qwen4 512K C=6=25088)
   raw_available        = RAM_total - RAM_os_desktop - RAM_streamed_kv - RAM_runtime_headroom
   R_safe_ceiling       = floor((raw_available * 0.85) / 1024) * 1024
   ```
   若 `R_safe_ceiling < 2048 MiB`，**fail-closed 拒绝**（错误码 `insufficient_host_ram`），并在诊断信息中提示该典配最低内存要求及适合当前主机的替代典配。
3. **负载需求与金字塔裁决（目标 `1 : 2.5 : 10`）**：
   ```text
   R_workload_demand = max(2048, floor((vram_kv_mib * scenario_multiplier) / 1024) * 1024)
   R_hot_kv          = clamp(min(R_safe_ceiling, R_workload_demand), 2048, P.resources.max_host_cache_mib)
   ```
   当宿主机内存等于该典配标称 `recommended_host_ram_gib` 且 `recommended_host_cache_mib <= R_safe_ceiling` 时，保持实机标定值；若宿主机内存偏小则按 `R_safe_ceiling` 自动降档并输出 `warnings`。
4. **典型主机演算对照**：

| 宿主机 RAM | 典配 | `RAM_streamed_kv` | `R_safe_ceiling` | `R_workload_demand` | 最终 `host-cache-mib` | 持久化 SSD | 结果 |
|---:|---|---:|---:|---:|---:|---:|---|
| 64 GiB | `muse.../workstation-512k-c6-nvfp4` | `0 MiB` | `41,984 MiB` | `16,384 MiB` | **`16,384 MiB` (16 GiB)** | `64 GiB` | PASS（`1 : 2.5 : 10`） |
| 64 GiB | `qwen4.../workstation-512k-c6-stream` | `25,088 MiB` | `20,480 MiB` | `18,432 MiB` | **`8,192 MiB` (8 GiB)**（标定稳态） | `64 GiB` | PASS（峰值 RSS ~36 GiB） |
| 32 GiB | `qwen4.../workstation-512k-c6-stream` | `25,088 MiB` | `< 0` | `18,432 MiB` | — | — | **FAIL-CLOSED (`insufficient_host_ram`)** |
| 32 GiB | `qwen4.../persistent-32k-c8-rk8v4` | `0 MiB` | `13,312 MiB` | `9,216 MiB` | **`4,096 MiB` (4 GiB)** | `64 GiB` | PASS（全显存） |
| 32 GiB | `muse.../balanced-64k-c8-int8` | `0 MiB` | `13,312 MiB` | `8,192 MiB` | **`8,192 MiB` (8 GiB)** | `32 GiB` | PASS |

---

## 4. 目录 JSON Schema（`atlasinfer_presets.v1.json`）

顶层字段约定：
- `schema_version`: 整数 `1`
- `catalog_id`: 字符串 `"atlasinfer-builtin-presets"`
- `engine_version`: 兼容基线版本（如 `"0.2.27"`）
- `default_image`: 默认受管镜像标签（如 `"atlasinfer:0.2.27-sm120a"`，发射强制 `pull_policy: "never"`）
- `ram_sizing_policy`: 三层内存规划常数与 4 档场景乘子
- `allowed_tuning_keys` / `forbidden_keys`: 白名单与黑名单数组（二者交集必须为空）
- `models`: 以规范 `model_id` 为键的字典，声明 `architecture`、`artifact_filename`、`artifact_sha256`、`external_ple_required`、`capabilities`、`default_preset_id`、`default_cache_subdir`
- `presets`: 典配对象数组，每项包含 `preset_id`（格式 `<model_id>/<preset_name>`）、`model_id`、`scenario`、`recommended`（每模型严格唯一）、`tuning`（Layer-2 键值对象）、`resources`（显存/内存/SSD/令牌池估算）、`atlasfabric`（受管容器默认字段）与 `verification`（上游实测摘要）

完整预置目录见同目录 [`atlasinfer_presets.v1.json`](./atlasinfer_presets.v1.json)（内置 Muse 4 档 + Qwen4 4 档，共 8 个预置典配）。

---

## 5. 标准化错误码（CLI 与 API 统一）

| 错误码 | HTTP 状态码 | 触发场景 |
|---|---:|---|
| `invalid_preset_schema` | 400 | 典配文件/目录结构损坏、重复键、含换行符或未知 `schema_version` |
| `unknown_preset_id` | 404 | 指定的 `preset_id` 或 `model_id` 不存在 |
| `forbidden_tuning_key` | 400 | Layer-2 `tuning` 出现 `forbidden_keys`（如 `admin-token`、`port`） |
| `unknown_tuning_key` | 400 | Layer-2 `tuning` 出现未登记白名单键 |
| `unsupported_model_capability` | 422 | 跨模型混配不兼容参数（如 Qwen4 传 `kv-page-budget` 或 Muse 传 `kv-resident`） |
| `uncertified_kv_dtype` | 422 | 指定 `kv-dtype` 不在目标模型已认证集合内 |
| `insufficient_host_ram` | 422 | 宿主机内存无法满足零 Swap 安全上限（`R_safe_ceiling < 2048 MiB`） |
| `insufficient_gpu_vram` | 422 | 目标 GPU 显存低于典配 `min_vram_gib` |
| `symlink_target_rejected` | 400 | 目标 `tuning.conf` 路径为符号链接或权限收敛失败 |
| `cache_dir_nested_with_model` | 422 | 持久化 `/cache` 目录与只读模型目录存在嵌套关系 |
| `alias_conflict` | 409 | 复用既有 K11 门禁：本地模型别名与现有模型池或云端模型冲突 |
| `revision_conflict` | 409 | 写入 `engines.json` 时 `expected_revision` 与当前版本代不匹配 |

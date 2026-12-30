# AtlasInfer v0.2.21 接入接口、遥测字典与 RSI 机器契约

> 本文档为 [requirements.md](./requirements.md) 的配套机器契约参考，所有路由、字段名、指标名、容器参数与实测基线均直接核对自 `AtlasInfer v0.2.21`（提交 `ae92c1f7e`）源码（`src/serve/http_server.cpp`、`src/serve/atlas_admin_http.cpp`、`src/serve/atlas_agent_http.cpp`、`docker/entrypoint.sh`、`scripts/muse-glimmer-1.5.sh`、`scripts/qwen4-35b.sh`、`tools/atlas/rsi/*.py`）与 RTX 5090 D 实测报告。

---

## 1. 离线 OCI 镜像与已验证模型制品清单

### 1.1 统一推理运行镜像（不含权重）

| 字段 | 实测值（`AtlasInfer v0.2.21`） |
| --- | --- |
| 镜像标签 | `atlasinfer:0.2.21-sm120a` |
| 本地 OCI 镜像 ID | `sha256:5c1db74a9bfc3468dc76098db9477335aa72a4b686559a6f41a16cdd4e01fd7e` |
| `docker save` 归档体积 / SHA-256 | `560 MiB`（展开 `1.48 GB`） / `45424a0a907fac9983d8875bc38ce2e70d06ff8d5c14f2345da070896b50fdc5` |
| 容器内版本标识 | `ORIGIN.json` 声明 `version: "0.2.21"`, `cuda_arch: "120a"`, `delivery_format: "oci-container"`（底层二进制自报 `ninfer-serve untagged+unknown`，核验以镜像 ID + `ORIGIN.json` 为准） |
| 实测运行环境 | Ubuntu 26.04.1 `x86_64`、Cgroup v2、单卡 RTX 5090 D 32 GB（CC 12.0）、Driver `615.71.09`、Docker `29.1.3`、NVIDIA Container Toolkit `1.20.1`、容器内 `libcudart 13.1.80` / `cuBLAS 13.2.2.2` |

### 1.2 双主力模型制品与基线能力

| 属性 | 模型 A：Muse Glimmer 1.5 30B NVFP4 | 模型 B：Qwen4-35B-A3B NVFP4 |
| --- | --- | --- |
| `served_model_id` | `muse-glimmer-1.5-30b-nvfp4` | `qwen4-35b-a3b-nvfp4` |
| 模型形态 | 52 层 Dense（39 SWA-2048 + 13 Global-NoPE）+ 内置 DFlash2 草稿器 + ViT-G/14 视觉塔；**无外置磁盘 PLE 表** | 稀疏 MoE（Flash-Next）+ MTP 组件 + 外置 40 GiB `O_DIRECT` BF16 n-gram PLE 表 |
| 制品文件与 SHA-256 | 单文件 v4：`Muse-Glimmer-1.5-30B-NVFP4-ninferall-v4.ninfer`（17.98 GiB）<br>`8233f24ad7c3e6c3572f78cb4946a2f8f8c2b12426ab5721e39ef08fc0de86da` | 主权重：`qwen4-35b-a3b-nvfp4.ninfer`<br>`b867f5769ab52645f2cc30ce19624e69e9f581612781c2ed72e32626c993902f`<br>外置 PLE 表：`Qwen4-35B-A3B-ngram-table-BF16-ninfer-v3.ninfer`<br>`2dae82829102881527d4f8401146638d121c784cdbd622dd7661d9a6ae3d5c7b` |
| 推荐默认档位 | `balanced`（W4A4 + `int8` KV + DFlash2-7 + 8-gram + `--disk-kv-async`，64K / 8 路，主机缓存 `auto` 上限 `8192 MiB` / 预留 `8192 MiB`） | `persistent`（`rk8v4` KV + `quartet-cost-aware` + `--disk-kv-async` + PLE 三档自适应限流，32K / 8 路，主机缓存 `auto` 上限 `4096 MiB` / 预留 `6144 MiB`） |
| 公开精度 / 实测吞吐证据（`v0.2.21`） | EvalPlus HumanEval+ **`92.68%`**（vs `exact` `90.85%`）、MBPP+ **`76.19%`**（vs `75.40%`）、BFCL v3 **`92.10%`**（vs `91.90%`），3.48× 提速零退化；8 路 74 轮 **`218.71 tok/s`**（`spill_sync=0`、停机 `1.94 s`）；真实 AF `:19200` `C=6` 混合双协议 **`301.93 tok/s`**（18/18 全过、0 卡顿） | 8 路 74 轮干净盘面 **`210.57 tok/s`**（`ple_p99=5.0 ms`、`spill_sync=0`、停机 `1.78–2.57 s`）；真实 AF `:19200` `C=6` 混合双协议 **`402.66–412.06 tok/s`**（18/18 全过、0 卡顿）；`desktop` 档工具链 `SpecStitch` TTFT 降 **-41.0%** |

---

## 2. 容器发射标准模板（AtlasFabric 受管适配器参考）

```bash
docker run --rm --pull=never --stop-timeout 90 \
  --name "<managed-container-name>" \
  --label "af.managed=true" \
  --label "af.root_id=<root-id>" \
  --label "af.deployment_id=<deployment-id>" \
  --label "af.runtime_generation=<gen>" \
  --label "af.config_fingerprint=<sha256>" \
  --user "$(id -u):$(id -g)" \
  --gpus "device=<gpu_id>" \
  --ulimit memlock=-1:-1 \
  --shm-size=1g \
  --memory=24g --memory-swap=24g \
  --mount "type=bind,src=<models_abs_path>,dst=/models,readonly" \
  --mount "type=bind,src=<cache_abs_path>,dst=/cache" \
  -p "127.0.0.1:<data_port>:8080" \
  -p "127.0.0.1:<admin_port>:8081" \
  "<pinned_image_id>" atlasinfer-serve "/models/<model_file>" ...
```

**容器入口环境变量约定（`docker/entrypoint.sh`）**：
- 默认桥接模式（推荐）：容器内监听 `0.0.0.0:8080`（数据）与 `0.0.0.0:8081`（管理），由 Docker `-p 127.0.0.1:<port>:<inner>` 强制收窄到宿主机回环。
- 若使用 `ATLASINFER_NETWORK_MODE=host`：容器内自动改绑 `127.0.0.1:18090` / `127.0.0.1:18091`（受管适配器仍优先使用桥接 + 显式回环映射，避免端口冲突）。

---

## 3. HTTP 端点全量契约

### 3.1 数据口（容器内 `:8080` → 宿主机 `127.0.0.1:<data_port>`，默认 `18090`）

| 路径 | 方法 | 加载期行为 | 语义与网关对接要点 |
| --- | --- | --- | --- |
| `/healthz` | `GET` | **始终 200** | 进程存活探针：`{"status":"ok","version":"..."}` |
| `/readyz` | `GET` | `503 model_loading` | **主就绪探针**：就绪返回 `200 {"status":"ready","state":"L0_ACTIVE"}`；未就绪/休眠/卸载返回 `503 {"status":"not_ready","state":"..."}` |
| `/health` | `GET` | `503 model_loading` | 兼容健康检查（休眠态 `L1_SLEEP` 仍返回 200，**不得单独替代 `/readyz`**） |
| `/v1/models` | `GET` | `503 model_loading` | 广告当前已加载的 `data[].id`；P2 必须核对与声明 `model_id` 一致 |
| `/v1/chat/completions` | `POST` | `503 model_loading` | OpenAI 协议（普通 + SSE），支持 `tools`、`chat_template_kwargs.enable_thinking`、`stream_options.include_usage`、`response_format`、`x_atlas_final_turn`；响应含 `reasoning_content`、`tool_calls`、缓存命中与 `x_atlas_metrics` |
| `/v1/messages` | `POST` | `503 model_loading` | Anthropic 协议（普通 + SSE），支持 `tools`、`thinking`（`disabled` 或 `enabled` + `budget_tokens >= 1024`）、`x_atlas_final_turn`；响应含 `cache_read_input_tokens` |
| `/v1/requests/:id/cancel` | `POST` | `503` | 主动取消指定在途请求（`200 {"ok":true,"cancelled":true}` / `404`） |

> **鉴权说明**：当引擎未设置 `--api-key` 时（本地回环受管部署默认），数据口免上游密钥；当显式设置 `--api-key` 时，`pre_route` 同时接受 `Authorization: Bearer <key>` 与 `x-api-key: <key>`，并按目标端点协议形状渲染 `401` 错误。

### 3.2 管理口（容器内 `:8081` → 宿主机 `127.0.0.1:<admin_port>`，默认 `18091`）

| 路径 | 方法 | 分类 | 语义与权限约束 |
| --- | --- | --- | --- |
| `/healthz` · `/readyz` · `/health` | `GET` | 只读探针 | 同数据口语义，响应头固定 `Cache-Control: no-store` |
| `/v1/status` | `GET` | **P4 / 监控核心只读源** | 返回 40+ 结构化运行态、内存、缓存与存储 I/O JSON 字段（见 §4） |
| `/metrics` | `GET` | **监控核心只读源** | Prometheus 0.0.4 文本格式，暴露 `atlas_*` 全量指标（见 §5） |
| `/debug/config` | `GET` | **RSI 只读源** | 返回构建信息与 `tunables` 白名单元数据（`value` / `allowed` / `min` / `max` / `requires_restart`） |
| `/debug/memory` | `GET` | 监控/RSI 只读源 | 详细 `smaps_rollup`、`cgroup_v2` 字节数、各 GPU 时钟/功耗/显存数组 |
| `/debug/slots` | `GET` | 监控/RSI 只读源 | 并发上限、已准入/峰值、running/prefilling/decode_ready/waiting/parked 槽位、KV 页数 |
| `/debug/cache` | `GET` | 监控/RSI 只读源 | 设备/主机状态槽、混合树块数、快照数、主机缓存已用/总量、命中与驱逐统计 |
| `/debug/profile` | `POST` | 调试（默认关） | 需启动时显式开启 `--enable-debug-endpoints=on`，否则返回 `403 debug_endpoints_disabled` |
| `/admin/metrics/reset` | `POST` | **受控写操作** | 清零存储 I/O 与 PLE 分位观测窗口，返回 `200 {"ok":true,"window_id":<N>}` |
| `/admin/model/sleep` | `POST` | **生命周期写操作** | Body `{"level":1\|2}`；在途请求非空返回 `409 model_busy`；注意 `qwen4_exp` `level=1` 实际执行容器内卸载并返回 `effective_level:2, state:"L2_UNLOADED"` |
| `/admin/model/wake` | `POST` | **生命周期写操作** | 从 `L1_SLEEP` / `L2_UNLOADED` 恢复至 `L0_ACTIVE` |
| `/admin/model/unload` | `POST` | **生命周期写操作** | 卸载权重至 `L2_UNLOADED` 并 `trim_host_allocator_heap()`；忙时 `409 model_busy` |
| `/admin/cache/evict` | `POST` | **维护写操作** | Body `{"tier":"vram"\|"ram"\|"nvme"\|"all"}`，返回 `slots_erased` 与 `files_removed` |

---

## 4. `GET /v1/status` 核心字段与告警阈值字典

| 分组 | JSON 字段名 | 类型 / 单位 | 正常基线与告警阈值 |
| --- | --- | --- | --- |
| **身份与状态** | `state` | string | `L0_ACTIVE` / `L1_SLEEP` / `L2_UNLOADED` / `LOADING` |
| | `model_id` | string | 与部署声明一致（如 `muse-glimmer-1.5-30b-nvfp4` / `qwen4-35b-a3b-nvfp4`） |
| | `kv_dtype` / `kv_policy` / `kv_anchor_budget_pct` | string / int | 当前生效 KV 格式（`int8`/`k8v4`/`rk8v4`/`bf16` 等）与锚点预算 |
| | `tier_planner` / `think_stitch` / `host_weight_policy` | string | 默认 `quartet-cost-aware` / (`off` 或 `tool-gap-spec`) / `evict` |
| | `metrics_window_id` | uint64 | 每次 `POST /admin/metrics/reset` 单调 +1 |
| **并发与 KV** | `max_concurrency` / `max_context` | uint32 | 当前并发槽数与最大上下文（如 `8 / 65536` 或 `8 / 32768`） |
| | `active_requests` / `queued_requests` | uint32 | 实时在途与排队请求数（RSI 试跑与 sleep 要求均为 `0`） |
| | `kv_pool_total_tokens` / `kv_pool_free_tokens` / `kv_pool_utilization_pct` | uint32 / % | KV 显存池容量与占用率 |
| | `prefill_stall_events` / `cache_thrash_evictions` | uint64 | Prefill 节流步数与前缀树/主机快照驱逐累计 |
| | `vram_used_mib` / `gpu_pstate_p0_ok` | float / bool | GPU 显存占用与显存频率健康（`false` → 黄警） |
| **内存与 Cgroup** | `cgroup_active` / `cgroup_limit_mib` / `cgroup_current_mib` / `cgroup_file_mib` / `peak_cgroup_anon_mib` | bool / float | 容器 24 GiB Cgroup 实时水位与匿名内存峰值 |
| | `host_ple_mib` / `host_weight_shadow_mib` / `peak_host_weight_shadow_mib` | float (MiB) | **`host_weight_shadow_mib >= 64` → 红警 / RSI 拦截**（默认 `evict` 正常 ≈ `0.0`） |
| | `swap_delta_mib` | float (MiB) | **`> 0` → 红警 / RSI 拦截**（正常恒为 `0.0`） |
| | `host_cache_budget_mib` / `host_cache_advisory` / `sync_wait_lower_bound_mib` | float / string | `healthy`（绿） / `tight`·`undersized`（黄警） |
| **存储 I/O** | `storage_io_status` / `storage_io_degraded` | string / bool | `ok`（绿）；`degraded_ple_read_tail`·`degraded_spill_wait`（黄警）；`degraded_rw_overlap`（红警）；**非 `ok` 触发 RSI 拦截** |
| | `ple_read_batches` / `ple_decode_read_batches` / `ple_read_p50_ms` / `ple_read_p99_ms` / `ple_read_max_ms` | uint64 / ms | 解码路径 PLE `O_DIRECT` 延迟分位（P99 `> 25 ms` 触发 `degraded_ple_read_tail`） |
| | `spill_sync_count` / `spill_sync_wait_ms_max` | uint64 / ms | 同步落盘阻塞统计（`--disk-kv-async` 正常为 `0`；`> 500 ms` 触发 `degraded_spill_wait`） |
| | `spill_async_count` / `spill_read_yields` | uint64 | 异步落盘数与后台写盘主动向恢复读让路次数 |
| | `restore_read_count` / `restore_read_ms_max` / `restore_write_overlaps` | uint64 / ms | 磁盘恢复读统计；**`restore_write_overlaps > 0` → 红警 / RSI 拦截**（正常恒为 `0`） |

> **P4 首期最小投影映射（对齐 `#249` §3 P4）**：
> `runtime_state ← state`，`served_model ← model_id`，`queue_depth ← queued_requests`，`engine_version ← ORIGIN.json / 镜像摘要元数据`（补充自容器 inspect，避免仅用底层版本串）。

---

## 5. Prometheus `/metrics` 专用指标字典（`atlas_*`）

AtlasFabric Phase 2 监控适配器解析以下已验证指标（均由 `append_atlas_prometheus_metrics()` 输出）：

- **生命周期与窗口**：`atlas_model_state`（`0=loading, 1=L0_ACTIVE, 2=L1_SLEEP, 3=L2_UNLOADED`）、`atlas_metrics_window_id`
- **显存与主机内存**：`atlas_vram_slab_bytes{part="weights|used|free"}`、`atlas_host_ram_bytes{part="ple|weight_shadow|weight_shadow_peak|evicted_file_cache|rss|anon|session_cache"}`、`atlas_cgroup_memory_bytes{field="limit|current|anon|anon_peak|file|swap"}`、`atlas_host_swap_delta_bytes`
- **存储 I/O 与异步落盘**：`atlas_host_cache_budget_bytes`、`atlas_host_cache_sync_lower_bound_bytes`、`atlas_ple_direct_read_latency_ms{quantile="0.5|0.99|max"}`、`atlas_ple_direct_read_batches_total`、`atlas_spill_sync_wait_ms_total`、`atlas_spill_sync_wait_ms_max`、`atlas_spill_read_yields_total`、`atlas_restore_write_overlaps_total`、`atlas_storage_io_degraded`
- **Quartet-GDS 分层前缀恢复**：`atlas_tier_restore_total{tier="vram|ram|nvme"}`、`atlas_tier_recompute_avoided_tokens_total`、`atlas_tier_collapse_protected_total`、`atlas_tier_rr_tail_evictions_total`
- **Tool-Gap SpecStitch**：`atlas_specstitch_queued_total`、`atlas_specstitch_completed_total`、`atlas_specstitch_preempted_total`、`atlas_specstitch_hits_total`、`atlas_specstitch_miss_total{reason="prefix_mismatch|evicted|not_ready"}`、`atlas_specstitch_skipped_final_turn_total`
- **Anchor KV 与工具环路守卫**：`atlas_kv_anchor_pages_total`、`atlas_kv_anchor_pages_used`、`atlas_kv_anchor_promotions_total`、`atlas_kv_anchor_demotions_total`、`atlas_tool_loop_guarded_total`

---

## 6. RSI 决策控制契约（Tier-1 白名单、诊断 Schema 与退出码）

### 6.1 Tier-1 参数白名单（全量 `requires_restart: true`）

| 参数键 | 类型 | 允许范围 / 枚举 | 备注（含跨仓缺口 G1） |
| --- | --- | --- | --- |
| `kv_dtype` | enum | Qwen4：`nvfp4`, `rk4v4`, `rk8v4`, `fp8`, `bf16`<br>Muse 1.5（需闭合 G1）：`int8`, `k8v4`, `bf16`, `nvfp4` | 必须按当前模型族允许子集校验 |
| `kv_policy` | enum | `nvfp4-vanilla`, `nvfp4-anchor-qsa` | 仅在 `nvfp4` KV 路径下有效 |
| `kv_anchor_budget_pct` | int | `[0, 25]` | Anchor KV 显存占比上限 |
| `tier_planner` | enum | `lru-uniform`, `rr-tail`, `quartet-cost-aware` | 生产推荐保持 `quartet-cost-aware` |
| `think_stitch` | enum | `off`, `pre-anchor`, `tool-gap-spec` | 低并发 Coding Agent 推荐 `tool-gap-spec` |
| `max_concurrency` | int | `[1, 8]` | 并发槽位上限 |
| `prefill_stall_budget_ms` | int | `[0, 500]` | 解码期预填节流预算 |
| `host_cache_mib` | int | `[0, 32768]` | 同时受宿主机/Cgroup 实际可用内存上限约束 |
| `host_weight_policy` | enum | `evict`, `pagecache`, `keep` | 生产安全基线推荐保持 `evict` |
| `max_context` | int | `[4096, 524288]` | 受目标模型架构及显存池上限约束 |
| `disk_kv_write_mib_s` | int | `[0, 2048]`（需闭合 G1 后纳入） | `0` = PLE 自适应限流；正整数 = 后台写盘硬上限 |

### 6.2 Advisor 诊断输出 JSON Schema（严格模式）

```json
{
  "bottleneck": "kv_pressure | prefill_stall | cache_thrash | memory_pressure | balanced",
  "hypothesis": "基于快照指标的可验证归因说明",
  "changes": { "tier_planner": "quartet-cost-aware" },
  "expected_delta": "预期对目标指标的改善方向与幅度"
}
```

### 6.3 回归裁判决策码与回滚动作

| 退出码 | 决策枚举 `decision` | 触发条件 | AtlasFabric 控制面必选动作 |
| --- | --- | --- | --- |
| `0` | `improved` | 全部硬回归门禁通过 + 可选外部语义裁判批准 + 目标指标改善 > 1% | 原子写入 `best_known_config.json`，追加账本，保留当前运行代 |
| `10` | `no_improvement_rolled_back` | 全部硬门禁通过，但目标指标未达 > 1% 显著改善 | **自动回滚**至 `previous_best_config`，重启复验 `/readyz == 200`，追加账本 |
| `11` | `regression_blocked` | 任一硬门禁失败（精度跌 > 0.02、`swap > 0`、`shadow >= 64 MiB`、`overlaps > 0`、`storage_io_status != ok`、基础用例失败或外部裁判否决） | **强制自动回滚**并记录完整 `regression_reasons`，标红告知用户并禁止重复提案 |
| `2` | `error` | 容器启动超时、采集失败、配置非法或内部异常 | 触发 `finally` 回滚至 `previous_best_config`，保留故障证据与待核验状态 |

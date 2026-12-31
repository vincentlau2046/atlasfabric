# AtlasInfer `0.2.x`（候选 `v0.2.26`）接口、遥测、热参与 `/v1/rsi/*` 参考契约

> **文档性质与验证边界**：本文档为 [requirements.md](./requirements.md) 的配套候选参考契约。以下路由、字段、指标、制品摘要及实测基线均源自 **`AtlasInfer v0.2.26`**（引擎侧提交 [`b9d690ddc`](https://github.com/vincentlau2046/AtlasInfer/tree/v0.2.26) / `0015d7881` + `4aa6fbbef`）的**上游回执与源码声明，尚未经 AtlasFabric 独立运行核验签收**（仅镜像 ID、`ORIGIN.json` 与 `atlasinfer-serve --version` / `--help` 已在 `vince-pc` 本机静态核实）。最终兼容以 AF P2/P4 真机核验为准。
>
> **P4 范围隔离**：`#249` 首期 **P4 仅消费 `GET :admin/v1/status` 并投影既定 9 字段只读白名单**；本文档中其余 `GET` 端点（`/metrics`、`/debug/*`、`/v1/rsi/*`）及全部 `PUT`/`PATCH`/`POST` 写面均属 **Phase 2/3 表外候选参考**，不构成 P4 范围、契约登记或实现授权。

---

## 1. 候选离线 OCI 镜像与模型制品输入（非 P2 裁决）

### 1.1 候选统一推理运行镜像（不含权重）

| 字段 | 候选值（`AtlasInfer v0.2.26`） | 核验状态 |
| --- | --- | --- |
| 镜像标签 | `atlasinfer:0.2.26-sm120a` | AF 本机 `docker images` 已见 |
| 本地 OCI 镜像 ID | `sha256:a6394e33e37899c27b9798b46a4280e2119618615767726b4472bed46755243d` | AF 本机 `docker images` 已核 |
| `docker save` 归档声明 | `559.4 MiB`（`586,550,784` 字节） / SHA-256 `90fca938ff0b36b5a501f5df83e84abbe0beb6fd7dba24e15188a17466ffb7c8` | AtlasInfer 侧回执，待 AF 核验 |
| 离线交付包构成（35 文件） | 上游声明由 `scripts/export-offline-bundle.sh` 导出，含 OCI tar、`manifest.json`、`SHA256SUMS`、排障/RSI/systemd/监控模板 | AtlasInfer 侧回执，待 AF 核验 |
| 容器内版本标识 | `atlasinfer-serve --version` 实测 `0.2.26+0015d7881 (nvcc 13.1.115, 120a)`；`ORIGIN.json` 实核 `version: "0.2.26"`, `cuda_arch: "120a"`, `delivery_format: "oci-container"`；`/healthz`、`/v1/status.build_version` 待真机运行核验 | 静态已核 / 运行态待 AF 核验 |
| 候选硬件边界 | **单卡 NVIDIA Blackwell（RTX 5090 / RTX 5090 D 32 GB，`sm_120a`，Linux x86_64）**；本机实测 Driver `615.71.09`、Docker `29.1.3`、NVIDIA Container Toolkit `1.20.1` | 宿主环境已核 / 兼容范围待 L01 |

### 1.2 候选模型制品清单（AtlasInfer 侧回执，待 L01 登记与 P2 选型复核）

| 属性 | 候选 A：Muse Glimmer 1.5 30B NVFP4 | 候选 B：Qwen4-35B-A3B NVFP4 |
| --- | --- | --- |
| `served_model_id` / `model_family` | `muse-glimmer-1.5-30b-nvfp4` / `muse_glimmer` | `qwen4-35b-a3b-nvfp4` / `qwen4_exp` |
| 模型形态 | 单文件 v4 + 内置 DFlash2 + ViT-G/14；无外置磁盘 PLE 表 | 稀疏 MoE + MTP + 外置 38.15 GiB `O_DIRECT` BF16 n-gram PLE 表 |
| 候选制品文件与上游声明 SHA-256（待 AF L01 实算核对） | `Muse-Glimmer-1.5-30B-NVFP4-ninferall-v4.ninfer`（17.98 GiB）<br>`8233f24ad7c3e6c3572f78cb4946a2f8f8c2b12426ab5721e39ef08fc0de86da` | 主权重：`qwen4-35b-a3b-nvfp4.ninfer`（20.94 GiB）<br>`b867f5769ab52645f2cc30ce19624e69e9f581612781c2ed72e32626c993902f`<br>外置 PLE：`Qwen4-35B-A3B-ngram-table-BF16-ninfer-v3.ninfer`（38.15 GiB）<br>`2dae82829102881527d4f8401146638d121c784cdbd622dd7661d9a6ae3d5c7b` |
| 候选参考档位 | `balanced`（`int8` KV + `--disk-kv-async` + `--disk-kv-gib 32`，64K / 8 路） | `persistent`（`rk8v4` KV + `--disk-kv-async` + `--disk-kv-gib 32`，32K / 8 路） |
| 上游实测参考数据（**AtlasInfer 侧回执，仅适用于单卡 RTX 5090 D，待 AF 独立核验**） | 上游回执：EvalPlus HumanEval+ `92.68%` / MBPP+ `76.19%` / BFCL v3 `92.10%`；`v0.2.24` 15 分钟烤机 3,600 轮；`v0.2.26` 74 轮 `220.96 tok/s`（`stalls_1s=0`）；RSI 抢占恢复 `2.93 ms`、`draft_tokens_cap 0→7` `+89.7% TPS` | 上游回执：`v0.2.24` 15 分钟烤机 3,384 轮；`v0.2.26` 74 轮 `202.01 tok/s`（`stalls_1s=0`、`ple_p99=5.0 ms`）；RSI 抢占恢复 `4.83 ms`、`decode_rounds 32→16` `+8.0% TPS` |

---

## 2. 容器发射骨架与令牌安全边界（P2 安全设计前置）

```bash
docker run --rm --pull=never --stop-timeout 90 \
  --read-only --tmpfs /tmp:rw,nosuid,nodev,size=256m --cap-drop=ALL \
  --health-cmd="curl -fsS http://127.0.0.1:8080/readyz" \
  --health-interval=15s --health-timeout=5s --health-start-period=60s --health-retries=3 \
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

**令牌传递威胁边界与 P2 独立安全设计前置（重要）**：
1. **已排除的不安全方式**：
   - 命令行 `--admin-token <secret>` 会直接出现在 `docker inspect Config.Cmd` 与宿主 `ps` 中；
   - 环境变量 `-e ATLASINFER_ADMIN_TOKEN=<secret>` 虽经 `/usr/local/bin/atlasinfer-entrypoint` 进程替换避开了 `Config.Cmd`，但**仍会在 `docker inspect Config.Env` 以及宿主 `docker run` 进程参数中明文暴露**，因此**不满足零明文泄漏要求**，本模板已移除 `-e` 令牌传参。
2. **P2 独立安全设计候选方向（待评审与实测确认，非本 docs 票定案）**：
   - AF 已静态核实 `atlasinfer-serve --help` 原生提供 `--config FILE`（INI/平铺 JSON 启动配置文件），且 `atlasinfer-entrypoint` 会将用户附加参数透传至 `atlasinfer-serve`；
   - 候选方案为由 AF 在受控凭据目录生成 `0600` 属主一致的只读配置文件并挂载至容器只读路径（例如 `--mount type=bind,src=<secret_conf>,dst=/run/af-secrets/serve.conf,readonly` + `--config /run/af-secrets/serve.conf`），从而令 `docker inspect Config.Cmd`、`Config.Env` 及宿主 `ps` 均不含令牌明文；须在 P2 独立安全设计中核实重复 `--config` 覆盖语义、容器退出后清理、文件权限及容器读取失败时的 fail-closed 行为。
3. **RSI Sidecar 套接字（Phase 3 表外参考）**：上游声明 `:8081/v1/rsi/*` 默认桥接 `/cache/rsi/control.sock`（权限 `0600`），仅在 Phase 3 独立安全与架构评审后启用。

---

## 3. HTTP 端点参考契约（按阶段严格隔离）

### 3.1 数据口（容器内 `:8080` → 宿主机 `127.0.0.1:<data_port>`，P2/P3 候选范围）

| 路径 | 方法 | 上游声明行为 | 网关对接要点（待 AF 实测） |
| --- | --- | --- | --- |
| `/healthz` | `GET` | 始终 200 | `{"status":"ok","version":"0.2.26+0015d7881"}` |
| `/readyz` | `GET` | 加载期 `503` / 就绪 `200` | 主就绪探针：`state == "L0_ACTIVE"` |
| `/v1/models` | `GET` | 加载期 `503` / 就绪 `200` | 校验已加载 `data[].id` 与声明模型匹配 |
| `/v1/chat/completions` | `POST` | OpenAI 普通 + SSE | 透传 Coding Agent 扩展字段；转发前剥离伪造 `X-Atlas-Rsi-Probe` / `X-Atlas-Admin-Token` |
| `/v1/messages` | `POST` | Anthropic 普通 + SSE | 透传 `tools`/`thinking`/`x_atlas_final_turn`；无密钥本地上游不发伪造 `x-api-key`（关联 #21/G4）；剥离伪造 `X-Atlas-*` 头 |
| `/v1/requests/:id/cancel` | `POST` | 取消在途请求 | 上游声明 `83–120 ms` 回收槽位，待 AF 实测 |

### 3.2 管理与 RSI 控制口（容器内 `:8081` → 宿主机 `127.0.0.1:<admin_port>`）

> **阶段归属硬约束**：仅 **`GET /v1/status` 的 9 字段白名单投影**属于 `#249` 首期 P4；标为 **`Phase 2/3（表外）`** 的全部新增读面与写面均待独立设计、安全评审及排期，**不得在 P4 中暴露或验收**。

| 路径 | 方法 | 鉴权 | 阶段归属 | 上游声明语义（待 AF 核验） |
| --- | --- | --- | --- | --- |
| **`/v1/status`** | `GET` | 读 | **P4（仅既定 9 字段白名单）** / Phase 2/3（全字段扩展） | P4 严格投影 9 字段；全量字段见 §4 仅作 Phase 2/3 参考 |
| `/healthz` · `/readyz` | `GET` | 读 | P2/P4 参考 | 管理口活性与就绪 |
| `/metrics` · `/debug/{config,memory,slots,cache}` | `GET` | 读 | **Phase 2/3（表外候选）** | 40 项 Prometheus 指标与脱敏运行态（不入 P4） |
| `/admin/model/{sleep,wake,unload}` · `/admin/cache/evict` | `POST` | **ADMIN** | P2 写面（待令牌安全设计） | 驻留三态控制（忙时 `409 model_busy`）与缓存清理 |
| `/admin/metrics/reset` | `POST` | **ADMIN** | **Phase 2/3（表外候选）** | 重置存储 I/O 观测窗口，递增 `metrics_window_id` |
| `/admin/runtime-knobs` (`GET`/`PATCH`) · `/admin/runtime-knobs/reset` (`POST`) | `GET`/`PATCH`/`POST` | 读 / **ADMIN** | **Phase 3（表外候选）** | 11 项 Class A 无锁热参读写与基线复位 |
| `/v1/rsi/workload-profile` (`GET`) · `/v1/rsi/workload-profile/reset` (`POST`) | `GET`/`POST` | 读 / **ADMIN** | **Phase 2/3（表外候选）** | 零 Prompt 匿名负载画像读/清零 |
| `/v1/rsi/preempt-watch` | `GET` | 读 | 引擎↔RSI 守护内部 | 长轮询前台抢占信号（AF 控制台不直调） |
| `/v1/rsi/status` · `/v1/rsi/proposals*` · `/v1/rsi/ledger` | `GET` | 读 | **Phase 2/3（表外候选）** | RSI 挂载态（未启返 `DETACHED`）、提案证据包、不可变账本 |
| `/v1/rsi/policy` (`PUT`) · `/v1/rsi/proposals/{id}/{approve,reject,rollback}` · `/v1/rsi/trigger` · `/v1/rsi/calibrate-nvme` | `PUT`/`POST` | **ADMIN** | **Phase 3（表外候选）** | 策略写面、提案审批/拒绝/回滚、手动演练与 NVMe 标定 |

---

## 4. `GET /v1/status` 字段参考字典（区分 P4 白名单与 Phase 2/3 扩展）

### 4.1 P4 既定 9 字段只读白名单映射（`#249` L04 唯一 P4 输出面）

AF P4 诊断响应只输出以下 9 个顶层字段（字段语义由 AF 适配器与真实镜像样本逐项核实，未核实字段标未知）：
`deployment_id`、`runtime_generation`、`observed_at`、`collection_state`、`reason_code`、`engine_version`（拟映射 `build_version`）、`runtime_state`（拟映射 `state`）、`served_model`（拟映射 `model_id`）、`queue_depth`（拟映射 `queued_requests`）。

### 4.2 Phase 2/3 表外扩展字段参考（上游声明，不入 P4）

| 分组 | 上游声明 JSON 字段名 | 类型 / 单位 | 上游参考告警阈值（待 AF 核验） |
| --- | --- | --- | --- |
| **运行态扩展** | `kv_dtype` / `kv_policy` / `tier_planner` / `think_stitch` / `host_weight_policy` / `runtime_knobs_generation` / `runtime_knobs_overridden` / `foreground_active_requests` / `foreground_request_seq` / `idle_seconds` / `metrics_window_id` | string / uint / s | 辅助监控与 RSI 展示 |
| **并发与 KV** | `max_concurrency` / `max_context` / `active_requests` / `kv_pool_total_tokens` / `kv_pool_free_tokens` / `kv_pool_utilization_pct` / `vram_used_mib` / `gpu_pstate_p0_ok` | uint / float / bool | `gpu_pstate_p0_ok == false` → 黄警 |
| **内存与 Cgroup** | `cgroup_active` / `cgroup_limit_mib` / `cgroup_current_mib` / `peak_cgroup_anon_mib` / `host_weight_shadow_mib` / `swap_delta_mib` / `host_cache_budget_mib` / `host_cache_advisory` / `sync_wait_lower_bound_mib` | bool / MiB / string | `shadow >= 64` 或 `swap > 0` → 红警；`host_cache_advisory != "healthy"` → 黄警 |
| **存储与自愈** | `storage_io_status` / `storage_io_degraded` / `ple_read_{p50,p99,max}_ms` / `spill_{sync_count,sync_wait_ms_max,async_count,read_yields,ple_backoffs}` / `disk_cache_{budget,used}_mib` / `disk_cache_evictions` / `disk_spill_errors` / `corrupt_disk_images_removed` / `disk_write_backoff_active` / `restore_write_overlaps` | string / uint / ms / bool | `disk_spill_errors > 0`、`overlaps > 0`、`degraded_rw_overlap`/`degraded_disk_write_error` → 红警 |
| **Agent 加速** | `specstitch`（`queued`/`completed`/`preempted`/`hits`/`miss_*`/`hit_rate`）、`tier_restore`、`tool_loop_guarded` | object / uint64 | 仅用于 Phase 2/3 监控展示 |

---

## 5. Prometheus `/metrics` 指标参考（Phase 2/3 表外，上游回执）

上游回执声明 `v0.2.22`–`v0.2.26` 新增配额/退避/自愈与 RSI 指标（共 40 项，上游自报与 `deploy/observability/{prometheus-alerts.yaml,grafana-dashboard.json}` 22/22 项匹配，待 AF Phase 2/3 独立核验）：
- `atlas_disk_cache_{budget,used}_bytes`、`atlas_disk_cache_evictions_total`、`atlas_spill_ple_backoffs_total`、`atlas_disk_spill_errors_total`、`atlas_corrupt_disk_images_removed_total`、`atlas_disk_write_backoff_active`
- `atlas_runtime_knobs_generation`、`atlas_idle_seconds`、`atlas_workload_requests_total{outcome="ok|cancelled|context_overflow|rejected_other|failed"}`

---

## 6. RSI Class A 热参、Proposal 与看门狗参考契约（Phase 3 表外，上游回执）

### 6.1 11 项无锁 Class A 运行期热参（`GET/PATCH /admin/runtime-knobs`，Phase 3 表外）

| 参数键 | 类型 | 上游声明合法范围 | 作用子系统 |
| --- | --- | --- | --- |
| `decode_rounds_per_prefill` | int | `[1, 4096]` | 预填前解码插入轮数 |
| `short_lead_threshold` | int | `[64, 4096]` | 热续写防冷切片阈值 |
| `prefill_max_skip` | int | `[1, 64]` | 冷提示最大被插队次数上限 |
| `admission_batch` | int | `[0, 64]` | 活跃解码期每轮准入上限 |
| `think_stitch_enabled` | bool | `available: true` 时可切 | 工具间隙后台 SpecStitch 热开关 |
| `specstitch_min_tokens` | int | `[16, 2048]` | 触发后台缝合最小后缀令牌数 |
| `draft_tokens_cap` | int | `[0, startup_max]` | 已捕获草稿图内动态步长上限 |
| `tool_loop_guard` | int | `[0, 64]` | 连续重复工具调用拦截阈值 |
| `disk_kv_write_mib_s` | int | `[0, 2048]` | 后台异步落盘写速硬上限 |
| `ple_backoff_pause_ms` | number | `[5.0, 100.0]` | 4 档 PLE 暂停阈值 |
| `disk_redundant_tail_gap` | int | `[128, 16384]` | 抑制冗余写盘尾差令牌阈值 |

> **安全红线**：`host_weight_policy` 锁定 `evict`；未经精度认证的 `kv_dtype` 不允许自由降级；安全基线（只读根、管理鉴权、回环绑定）永不可被 RSI 修改。

### 6.2 Proposal JSON 合成参考样例（`GET /v1/rsi/proposals/{id}`，Phase 3 表外）

```json
{
  "id": "rsi-prop-example-0001",
  "status": "pending | applied_canary | approved_scheduled | committed | rejected | rolled_back | expired",
  "model_id": "example-model-nvfp4",
  "model_family": "example_family",
  "knob_class": "A_hot_reload | B_idle_restart",
  "requires_restart": false,
  "created_at_utc": "2026-01-01T00:00:00+00:00",
  "expires_at_utc": "2026-01-04T00:00:00+00:00",
  "diff": { "draft_tokens_cap": { "from": 0, "to": 7 } },
  "workload_basis": {
    "requests_observed": 64,
    "requests_ok": 64,
    "prefix_reuse_rate": 0.90,
    "c1_share": 0.85,
    "signals": ["single_agent_tool_heavy"]
  },
  "evidence": {
    "objective": "balanced",
    "baseline": { "aggregate_tok_s": 100.0, "ttft_p50_ms": 70.0, "gap_p99_ms": 13.0, "canary_pass_rate": 1.0 },
    "candidate": { "aggregate_tok_s": 150.0, "ttft_p50_ms": 55.0, "gap_p99_ms": 14.0, "canary_pass_rate": 1.0 },
    "primary_gain_pct": 35.0,
    "delta_summary": "synthetic example proposal"
  },
  "safety_invariants": {
    "swap_delta_mib": 0.0,
    "restore_write_overlaps": 0,
    "disk_spill_errors": 0,
    "storage_io_status": "ok",
    "precision_canary_pass": true
  },
  "rationale": "Synthetic example for schema illustration.",
  "approval": null,
  "canary": null
}
```

### 6.3 上游声明 24h 灰度看门狗自动回滚判据（Phase 3 表外参考）

1. 存储或内存硬不变量破坏：`storage_io_status != "ok"`、`swap_delta_mib` 升高、`restore_write_overlaps` 升高或 `disk_spill_errors` 升高；
2. 前台失败率激增：新增请求 `>= 5` 且失败率 `> 5%`；
3. TTFT 尾延迟恶化：新增请求 `>= 10` 且 `> 3000 ms` 分桶占比相对基线跃升 `>= 25 pp`（且总占比 `>= 35%`）。

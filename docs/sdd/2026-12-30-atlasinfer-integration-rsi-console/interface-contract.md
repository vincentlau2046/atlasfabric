# AtlasInfer v0.2.26 接入接口、遥测字典、热参原语与 `/v1/rsi/*` 机器契约

> 本文档为 [requirements.md](./requirements.md) 的配套机器契约参考，所有路由、字段名、指标名、容器参数与实测基线均直接核对自 **`AtlasInfer v0.2.26`**（[`b9d690ddc`](https://github.com/vincentlau2046/AtlasInfer/tree/v0.2.26)，引擎提交 `0015d7881` + RSI 去混杂修补 `4aa6fbbef`）源码（`src/serve/http_server.cpp`、`src/serve/atlas_admin_http.cpp`、`include/ninfer/runtime_knobs.h`、`include/ninfer/workload_fingerprint.h`、`docker/entrypoint.sh`、`scripts/{muse-glimmer-1.5,qwen4-35b,export-offline-bundle,atlasinfer-rsi}.sh`、`tools/atlas/rsi/*.py`）与 RTX 5090 D 实测报告。

---

## 1. 离线 OCI 镜像、交付包与已验证模型制品清单

### 1.1 统一推理运行镜像与自包含离线交付包（不含权重）

| 字段 | 实测值（`AtlasInfer v0.2.26`） |
| --- | --- |
| 镜像标签 | `atlasinfer:0.2.26-sm120a` |
| 本地 OCI 镜像 ID | `sha256:a6394e33e37899c27b9798b46a4280e2119618615767726b4472bed46755243d` |
| `docker save` 归档体积 / SHA-256 | `559.4 MiB`（`586,550,784` 字节） / `90fca938ff0b36b5a501f5df83e84abbe0beb6fd7dba24e15188a17466ffb7c8` |
| 离线交付包构成（35 文件） | 由 `scripts/export-offline-bundle.sh` 导出，含 OCI tar、`manifest.json`、`SHA256SUMS`、`verify-and-load.sh`、启动/预检/脱敏排障/门禁脚本、`scripts/atlasinfer-rsi`、`tools/atlas/rsi/*.py`、`deploy/systemd/{atlasinfer-muse-glimmer,atlasinfer-qwen4,atlasinfer-rsi}.service` 与 `deploy/observability/{prometheus-alerts.yaml,grafana-dashboard.json}` |
| 容器内真实版本标识 | 二进制、`/healthz`、`X-NInfer-Version` 与 `/v1/status.build_version` 统一上报 `0.2.26+0015d7881`；`ORIGIN.json` 声明 `version: "0.2.26"`, `cuda_arch: "120a"`, `delivery_format: "oci-container"` |
| 认证硬件边界（唯一） | **单卡 NVIDIA Blackwell（RTX 5090 / RTX 5090 D 32 GB，`sm_120a`，Linux x86_64）**；Ubuntu 26.04.1、Cgroup v2、Driver `615.71.09`、Docker `29.1.3`、NVIDIA Container Toolkit `1.20.1`、容器内 `nvcc 13.1.115` / `libcudart 13.1.80` / `cuBLAS 13.2.2.2` |

### 1.2 双主力模型制品与 `v0.2.24–v0.2.26` 实测基线

| 属性 | 模型 A：Muse Glimmer 1.5 30B NVFP4 | 模型 B：Qwen4-35B-A3B NVFP4 |
| --- | --- | --- |
| `served_model_id` / `model_family` | `muse-glimmer-1.5-30b-nvfp4` / `muse_glimmer` | `qwen4-35b-a3b-nvfp4` / `qwen4_exp` |
| 模型形态 | 52 层 Dense（39 SWA-2048 + 13 Global-NoPE）+ 内置 DFlash2 草稿器 + ViT-G/14 视觉塔；**无外置磁盘 PLE 表** | 稀疏 MoE（Flash-Next）+ MTP 组件 + 外置 38.15 GiB `O_DIRECT` BF16 n-gram PLE 表 |
| 制品文件与 SHA-256 | 单文件 v4：`Muse-Glimmer-1.5-30B-NVFP4-ninferall-v4.ninfer`（17.98 GiB）<br>`8233f24ad7c3e6c3572f78cb4946a2f8f8c2b12426ab5721e39ef08fc0de86da` | 主权重：`qwen4-35b-a3b-nvfp4.ninfer`（20.94 GiB）<br>`b867f5769ab52645f2cc30ce19624e69e9f581612781c2ed72e32626c993902f`<br>外置 PLE 表：`Qwen4-35B-A3B-ngram-table-BF16-ninfer-v3.ninfer`（38.15 GiB）<br>`2dae82829102881527d4f8401146638d121c784cdbd622dd7661d9a6ae3d5c7b` |
| 推荐默认档位 | `balanced`（W4A4 + `int8` KV + DFlash2-7 + 8-gram + `--disk-kv-async` + `--disk-kv-gib 32`，64K / 8 路，主机缓存 `auto` 上限 `8192 MiB` / 预留 `8192 MiB`） | `persistent`（`rk8v4` KV + `quartet-cost-aware` + `--disk-kv-async` + `--disk-kv-gib 32` + 4 档 PLE 退避，32K / 8 路，主机缓存 `auto` 上限 `4096 MiB` / 预留 `6144 MiB`） |
| 商用与 RSI 实测基线（RTX 5090 D） | EvalPlus HumanEval+ `92.68%` / MBPP+ `76.19%` / BFCL v3 `92.10%`（3.48× 零退化）；`v0.2.24` 15 分钟耐力烤机 3,600 轮 / 1,435 次在线 LRU 驱逐 / 0 卡顿 / 0 FD 漂移；`v0.2.26` 74 轮 **`220.96 tok/s`**（`worst 926.56 ms`、`stalls_1s=0`、停机 `1.24 s`）；RSI 前台抢占恢复 **`2.93 ms`**、去混杂 `draft_tokens_cap 0→7` **`+89.7% TPS / 4/4 Canary`** | `v0.2.24` 15 分钟耐力烤机 3,384 轮 / 1,331 次在线 LRU 驱逐 / 389 次 PLE 退避 / 0 卡顿 / 0 FD 漂移；`v0.2.26` 74 轮 **`202.01 tok/s`**（`worst 520.54 ms`、`stalls_1s=0`、`ple_p99=5.0 ms`、停机 `1.70 s`）；RSI 前台抢占恢复 **`4.83 ms`**、去混杂 `decode_rounds 32→16` **`+8.0% TPS / 4/4 Canary`** |

---

## 2. 容器发射标准模板（只读安全基线 + 零命令行令牌泄漏）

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
  -e "ATLASINFER_ADMIN_TOKEN=<random-64hex-token>" \
  --mount "type=bind,src=<models_abs_path>,dst=/models,readonly" \
  --mount "type=bind,src=<cache_abs_path>,dst=/cache" \
  -p "127.0.0.1:<data_port>:8080" \
  -p "127.0.0.1:<admin_port>:8081" \
  "<pinned_image_id>" atlasinfer-serve "/models/<model_file>" ...
```

**关键安全与挂载约束**：
- **`docker/entrypoint.sh` 环境变量注入**：检测 `ATLASINFER_ADMIN_TOKEN` / `ATLASINFER_API_KEY`（拒绝含换行符字符），通过进程替换 `--config <(emit_serve_config)` 传入 `atlasinfer-serve`，**`docker inspect Config.Cmd` 零明文令牌泄漏**。
- **RSI Sidecar 共享套接字**：引擎默认将 `:8081/v1/rsi/*` 桥接至 `unix://<disk_kv_parent>/rsi/control.sock`（即容器内 `/cache/rsi/control.sock`，对应宿主机 `<cache_abs_path>/rsi/control.sock`，权限 `0600`，与容器 `--user "$(id -u):$(id -g)"` 同属主；亦可用 `--rsi-control-endpoint` 显式覆盖为其他 Unix 路径或 `http://...`）。

---

## 3. HTTP 端点全量契约

### 3.1 数据口（容器内 `:8080` → 宿主机 `127.0.0.1:<data_port>`，默认 `18090`）

| 路径 | 方法 | 加载期行为 | 语义与网关对接要点 |
| --- | --- | --- | --- |
| `/healthz` | `GET` | **始终 200** | `{"status":"ok","version":"0.2.26+0015d7881"}` |
| `/readyz` | `GET` | `503 model_loading` | **主就绪探针**：`200 {"status":"ready","state":"L0_ACTIVE"}` |
| `/v1/models` | `GET` | `503 model_loading` | 广告已加载 `data[].id` |
| `/v1/chat/completions` | `POST` | `503 model_loading` | OpenAI 协议（普通 + SSE），支持 `tools`、`chat_template_kwargs`、`stream_options`、`response_format`、`x_atlas_final_turn`；超长上下文返回清晰 `400 context_length_exceeded` |
| `/v1/messages` | `POST` | `503 model_loading` | Anthropic 协议（普通 + SSE），支持 `tools`、`thinking`（`budget_tokens >= 1024`）、`x_atlas_final_turn` |
| `/v1/requests/:id/cancel` | `POST` | `503` | 取消在途请求（普通与三协议流式均支持，`83–120 ms` 回收槽位） |

> **代理安全要求**：转发外部用户请求至 `:8080` 前必须剥离 `X-Atlas-Rsi-Probe` 与 `X-Atlas-Admin-Token` 头（仅宿主机 RSI 守护进程携带鉴权 `X-Atlas-Rsi-Probe: 1` 用于零污染影子试验）。

### 3.2 管理与 RSI 控制口（容器内 `:8081` → 宿主机 `127.0.0.1:<admin_port>`，默认 `18091`）

> 所有带 **`ADMIN`** 标记的写路由在配置 `ATLASINFER_ADMIN_TOKEN` 后均强制校验 `Authorization: Bearer <token>`、`x-api-key: <token>` 或 `X-Atlas-Admin-Token: <token>`，缺失或错误一律返回 `401 invalid_api_key`。

| 路径 | 方法 | 鉴权 | 实现侧 | 语义 |
| --- | --- | --- | --- | --- |
| `/healthz` · `/readyz` · `/v1/status` · `/metrics` | `GET` | 读 | 引擎 C++ | 存活、就绪、全量结构化状态（见 §4）与 40 项 Prometheus 指标（见 §5） |
| `/debug/{config,memory,slots,cache}` | `GET` | 读 | 引擎 C++ | 脱敏配置（含分模型族 `kv_dtype.allowed` 与 `runtime_knobs` 快照）、内存、槽位与缓存结构 |
| `/admin/metrics/reset` | `POST` | **ADMIN** | 引擎 C++ | 清零存储 I/O 与 PLE 分位观测窗口，递增 `metrics_window_id` |
| `/admin/model/{sleep,wake,unload}` · `/admin/cache/evict` | `POST` | **ADMIN** | 引擎 C++ | 生命周期三态控制（忙时 `409 model_busy`）与缓存分级清理 |
| **`/admin/runtime-knobs`** | `GET` | 读 | 引擎 C++ | 返回 11 项 Class A 无锁热参的 `current`、`baseline`、`bounds`、`generation`、`overridden_keys` |
| **`/admin/runtime-knobs`** | `PATCH` | **ADMIN** | 引擎 C++ | 事务性热更新（`{"changes":{...}}`）；任一键未知或越界返回 `400` 零部分写入，合法变更零重启毫秒生效 |
| **`/admin/runtime-knobs/reset`** | `POST` | **ADMIN** | 引擎 C++ | 原子回滚全部 11 项 Class A 热参至启动基线 |
| **`/v1/rsi/workload-profile`** | `GET` | 读 | 引擎 C++ | 返回零 Prompt 匿名流量直方图、`idle_seconds`、`foreground_active_requests`、`foreground_request_seq` 与确定性瓶颈信号 |
| **`/v1/rsi/workload-profile/reset`** | `POST` | **ADMIN** | 引擎 C++ | 清零当前负载画像统计窗口 |
| **`/v1/rsi/preempt-watch`** | `GET` | 读 | 引擎 C++ | 长轮询 `?since_seq=<N>&timeout_ms=<10..15000>`，真实前台请求到达时 `< 1 ms` 唤醒返回 `{"preempted":true,...}` |
| **`/v1/rsi/status`** | `GET` | 读 | `:8081` 桥接 | 守护未启返回 `200 {"attached":false,"state":"DETACHED"}`；已挂载返回实时状态机态、活跃灰度提案 ID、闲时窗与 NVMe 标定摘要 |
| **`/v1/rsi/policy`** | `GET` / `PUT` | 读 / **ADMIN** | `:8081` 桥接 | 读取/更新自治模式（`off` / `observe_only` / `propose_and_approve` / `auto_hot_only`）、闲时窗 `HH:MM`、目标、灰度时长与允许热参 |
| **`/v1/rsi/proposals`** | `GET` | 读 | `:8081` 桥接 | 列出提案（支持 `?status=pending\|applied_canary\|approved_scheduled\|committed\|rejected\|rolled_back\|expired`） |
| **`/v1/rsi/proposals/{id}`** | `GET` | 读 | `:8081` 桥接 | 获取单条提案完整证据包（见 §6.2 Schema） |
| **`/v1/rsi/proposals/{id}/approve`** | `POST` | **ADMIN** | `:8081` 桥接 | Body `{"apply_timing":"immediate"\|"next_idle_window","approved_by":"...","comment":"..."}`；Class A 立即热生效进 `applied_canary` |
| **`/v1/rsi/proposals/{id}/reject`** | `POST` | **ADMIN** | `:8081` 桥接 | 拒绝提案并将 diff 签名记入冷却黑名单（默认 14 天不重复提出） |
| **`/v1/rsi/proposals/{id}/rollback`** | `POST` | **ADMIN** | `:8081` 桥接 | 原子还原至 `previous_values` 并记账 `proposal_rolled_back` |
| **`/v1/rsi/trigger`** | `POST` | **ADMIN** | `:8081` 桥接 | 触发一次可抢占闲时演练（支持 `{"dry_run":true}`）；真实请求到达自动中止返回 `outcome:"preempted"` |
| **`/v1/rsi/calibrate-nvme`** | `POST` | **ADMIN** | `:8081` 桥接 | 执行 Class C `O_DIRECT` NVMe pSLC 拐点标定（`{"probe_mib_per_tier":256,"tiers_mib_s":[64,128,256,512]}`），探针文件自动清理 |
| **`/v1/rsi/ledger`** | `GET` | 读 | `:8081` 桥接 | 读取不可变追加写审计账本（`?limit=200`） |

---

## 4. `GET /v1/status` 核心字段与告警阈值字典（`v0.2.26` 实核）

| 分组 | JSON 字段名 | 类型 / 单位 | 正常基线与告警阈值 |
| --- | --- | --- | --- |
| **身份与状态** | `state` / `model_id` / `build_version` | string | `L0_ACTIVE` 等；`0.2.26+0015d7881` |
| | `kv_dtype` / `kv_policy` / `tier_planner` / `think_stitch` / `host_weight_policy` | string | `int8`/`rk8v4`、`quartet-cost-aware`、`evict` |
| | `runtime_knobs_generation` / `runtime_knobs_overridden` | uint64 / string[] | 当前 Class A 热参代次与覆盖键列表 |
| | `foreground_active_requests` / `foreground_request_seq` / `idle_seconds` | uint32 / uint64 / s | 排除 RSI 探针后的真实用户并发、序号与连续空闲秒数 |
| | `metrics_window_id` | uint64 | 每次 `/admin/metrics/reset` 单调 +1 |
| **并发与 KV** | `max_concurrency` / `max_context` / `active_requests` / `queued_requests` | uint32 | 实时总槽位与排队深度 |
| | `kv_pool_total_tokens` / `kv_pool_free_tokens` / `kv_pool_utilization_pct` | uint32 / % | KV 池水位 |
| | `vram_used_mib` / `gpu_pstate_p0_ok` | float / bool | `gpu_pstate_p0_ok == false` → 黄警 |
| **内存与 Cgroup** | `cgroup_active` / `cgroup_limit_mib` / `cgroup_current_mib` / `peak_cgroup_anon_mib` | bool / MiB | 24 GiB Cgroup 水位与峰值 |
| | `host_weight_shadow_mib` / `swap_delta_mib` | MiB | **`shadow >= 64` 或 `swap > 0` → 致命红警 / 自动回滚** |
| | `host_cache_budget_mib` / `host_cache_advisory` / `sync_wait_lower_bound_mib` | MiB / string | `healthy`（绿） / `tight`·`undersized`（黄警） |
| **存储与自愈** | `storage_io_status` / `storage_io_degraded` | string / bool | `ok`（绿）；`degraded_ple_read_tail`·`degraded_spill_wait`（黄）；`degraded_rw_overlap`·`degraded_disk_write_error`（红）；**非 `ok` 触发看门狗自动回滚** |
| | `ple_read_p50_ms` / `ple_read_p99_ms` / `ple_read_max_ms` | ms | P99 `> 25 ms` 报 `degraded_ple_read_tail` |
| | `spill_sync_count` / `spill_sync_wait_ms_max` / `spill_async_count` / `spill_read_yields` / `spill_ple_backoffs` | uint64 / ms | 脱离页环异步写盘与 4 档 PLE 退避统计 |
| | `disk_cache_budget_mib` / `disk_cache_used_mib` / `disk_cache_evictions` | MiB / uint64 | 32 GiB 自动配额占用与在线 LRU 驱逐数 |
| | `disk_spill_errors` / `corrupt_disk_images_removed` / `disk_write_backoff_active` / `restore_write_overlaps` | uint64 / bool | **`disk_spill_errors > 0` 或 `overlaps > 0` → 致命红警 / 自动回滚** |
| **Agent 加速** | `specstitch`（`queued`/`completed`/`preempted`/`hits`/`miss_*`/`hit_rate`） | object | Coding Agent 工具间隙缝合漏斗 |
| | `tier_restore`（`vram`/`ram`/`nvme`/`recompute_avoided_tokens`/`collapse_protected`） | object | Quartet-GDS 分层前缀恢复汇总 |
| | `tool_loop_guarded` | uint64 | 重复工具调用环路拦截数 |

---

## 5. Prometheus `/metrics` 指标字典（共 40 项，22/22 告警与看板实测对齐）

除 `v0.2.21` 既有指标外，`v0.2.22`–`v0.2.26` 新增并经活体 `/metrics` 契约校验的指标：
- **配额、退避与自愈**：`atlas_disk_cache_budget_bytes`、`atlas_disk_cache_used_bytes`、`atlas_disk_cache_evictions_total`、`atlas_spill_ple_backoffs_total`、`atlas_disk_spill_errors_total`、`atlas_corrupt_disk_images_removed_total`、`atlas_disk_write_backoff_active`
- **RSI Phase 1/2 指标**：`atlas_runtime_knobs_generation`、`atlas_idle_seconds`、`atlas_workload_requests_total{outcome="ok|cancelled|context_overflow|rejected_other|failed"}`
- **开箱观测资产**：仓内 [deploy/observability/prometheus-alerts.yaml](https://github.com/vincentlau2046/AtlasInfer/blob/v0.2.26/deploy/observability/prometheus-alerts.yaml)（11 条规则）与 [grafana-dashboard.json](https://github.com/vincentlau2046/AtlasInfer/blob/v0.2.26/deploy/observability/grafana-dashboard.json)（10 面板）引用的 22/22 项指标已通过静态与活体 `/metrics` 100% 匹配校验。

---

## 6. RSI Class A 热参字典与标准 Proposal 契约

### 6.1 11 项无锁 Class A 运行期热参（`GET/PATCH /admin/runtime-knobs`，零重启生效）

| 参数键 | 类型 | 合法范围 | 作用子系统 |
| --- | --- | --- | --- |
| `decode_rounds_per_prefill` | int | `[1, 4096]` | 预填前解码插入轮数（平衡冷 TTFT 与活跃 ITL） |
| `short_lead_threshold` | int | `[64, 4096]` | 热续写防冷切片预填充令牌门槛（默认 `512`） |
| `prefill_max_skip` | int | `[1, 64]` | 冷提示最大被插队次数上限（默认 `8`） |
| `admission_batch` | int | `[0, 64]` | 活跃解码期每轮准入上限（`0` = 默认策略） |
| `think_stitch_enabled` | bool | `available: true` 时可切 | 工具间隙后台 SpecStitch 热开关（`persistent`/`balanced` 启动亦可零重启开启） |
| `specstitch_min_tokens` | int | `[16, 2048]` | 触发后台缝合的最小净回复后缀令牌数 |
| `draft_tokens_cap` | int | `[0, startup_max]` | 已捕获草稿图内的动态草稿步长上限（Muse `0..7` / Qwen4 `desktop` `0..4`） |
| `tool_loop_guard` | int | `[0, 64]` | 连续重复工具调用拦截阈值（`0` = 关） |
| `disk_kv_write_mib_s` | int | `[0, 2048]` | 后台异步落盘写速硬上限（`0` = 4 档 PLE 自适应） |
| `ple_backoff_pause_ms` | number | `[5.0, 100.0]` | 4 档 PLE 暂停阈值（默认 `25.0 ms`，各档按 `0.32x/0.60x/1.0x` 缩放） |
| `disk_redundant_tail_gap` | int | `[128, 16384]` | 抑制冗余 `PrivateEndpoint` 写盘的尾差令牌阈值（默认 `1024`） |

> **永不纳入自动探索的红线**：`host_weight_policy` 锁定 `evict`；未经精度认证的 `kv_dtype` 不允许自由降级；安全基线（`--admin-token`、`--read-only`、回环绑定）永不可被 RSI 修改。

### 6.2 标准 Proposal JSON 契约（`GET /v1/rsi/proposals/{id}`）

```json
{
  "id": "rsi-prop-20261230-104550-1fdb5c",
  "status": "pending | applied_canary | approved_scheduled | committed | rejected | rolled_back | expired",
  "model_id": "muse-glimmer-1.5-30b-nvfp4",
  "model_family": "muse_glimmer",
  "knob_class": "A_hot_reload | B_idle_restart",
  "requires_restart": false,
  "created_at_utc": "2026-12-30T10:45:50+00:00",
  "expires_at_utc": "2027-01-02T10:45:50+00:00",
  "diff": { "draft_tokens_cap": { "from": 0, "to": 7 } },
  "workload_basis": {
    "requests_observed": 74,
    "requests_ok": 74,
    "prefix_reuse_rate": 0.9664,
    "c1_share": 0.87,
    "signals": ["single_agent_tool_heavy"]
  },
  "evidence": {
    "objective": "balanced",
    "baseline": { "aggregate_tok_s": 97.0, "ttft_p50_ms": 72.9, "gap_p99_ms": 13.2, "canary_pass_rate": 1.0 },
    "candidate": { "aggregate_tok_s": 183.9, "ttft_p50_ms": 51.9, "gap_p99_ms": 14.3, "canary_pass_rate": 1.0 },
    "primary_gain_pct": 48.8,
    "delta_summary": "TPS +89.7% (97.0->183.9), TTFT P50 -28.8% (72.9->51.9 ms), Gap P99 +8.0% (13.2->14.3 ms), Canary 100%, 0 Swap, 0 Overlaps"
  },
  "safety_invariants": {
    "swap_delta_mib": 0.0,
    "restore_write_overlaps": 0,
    "disk_spill_errors": 0,
    "storage_io_status": "ok",
    "precision_canary_pass": true
  },
  "rationale": "Restore draft_tokens_cap=0 -> 7 for single-agent speedup.",
  "approval": null,
  "canary": null
}
```

### 6.3 24h 灰度看门狗自动回滚判据（`applied_canary → rolled_back`）

提案批准生效进入 `applied_canary` 后，RSI 守护进程定期轮询 `/v1/status` 与 `/v1/rsi/workload-profile`，满足以下任一条件即自动热还原 `previous_values` 并追加 `canary_auto_rollback` 账本记录：
1. 存储或内存硬不变量破坏：`storage_io_status != "ok"`、`swap_delta_mib` 升高、`restore_write_overlaps` 升高或 `disk_spill_errors` 升高；
2. 前台失败率激增：新增请求 `>= 5` 且失败率 `> 5%`；
3. TTFT 尾延迟严重恶化：新增请求 `>= 10` 且 `> 3000 ms` 分桶占比相对基线跃升 `>= 25 pp`（且总占比 `>= 35%`）。

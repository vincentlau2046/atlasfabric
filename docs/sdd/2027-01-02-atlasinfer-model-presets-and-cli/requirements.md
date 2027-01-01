# AtlasInfer 分模型典型配置（内置典配）、配置规范与 CLI 导入能力需求提案

> **文档性质**：纯文档需求、配置规范、CLI/API 契约与预置典配目录提案（docs-only，零代码改动、零版本位变更，不触碰 `packages/**` / `scripts/**` / `af-native-api-contract.md`，供整体层 `altasfabric-review` 与跨端交接面 `fabric-main` 评审与后续实现线接手）。
>
> **AtlasFabric 基线**：`origin/main@90a66f7`（`v0.1.78`，P1–P4 本地推理受管容器与 9 字段只读 RSI 诊断均已上线实测）。
>
> **AtlasInfer 上游事实源**：[`AtlasInfer v0.2.27`](https://github.com/vincentlau2046/AtlasInfer/commit/5f2e8df26cf9c5dfe0468d6a0adbca61ce709103)（镜像 `atlasinfer:0.2.27-sm120a`，提交 `5f2e8df26`，配套单一事实源 `configs/atlasinfer/presets/catalog.json` 与 `docs/atlasinfer-model-presets-spec.md`）。**本提案中的实机性能、精度与内存观测数据均来自单卡 RTX 5090 D 32 GB / 61 GiB RAM 宿主机在 `AtlasFabric 0.1.78` 上的真机生产部署记录；最终纳入 `packages/**` 仍须走 AF 自身实现线单测与 `product-e2e` 签收。**

---

## 1. 背景与痛点（基于 `AtlasFabric 0.1.78 + AtlasInfer v0.2.27` 真机部署复盘）

在 `v0.1.72`–`v0.1.78` 落地 P2–P4 后，AtlasFabric 已能用加固只读容器、`0600` 零明文 `serve.conf`、独占 GPU 租约与严格 9 字段 P4 诊断纳管 AtlasInfer。但在真实单卡 RTX 5090 D 32 GB / 61 GiB RAM 工作站同时部署 **Meta Muse Glimmer 1.5 30B NVFP4** 与 **Qwen4-35B-A3B NVFP4**（`C=6 / 512K / 64 GiB` 持久化 SSD KV）时，暴露出三个明显的产品化缺口：

1. **单一通用模板无法表达模型架构差异**：当前 `packs_catalog.json` 仅有单一 `llm.atlasinfer` 占位条目，发射固定为 `serve /models/<file> --config /run/af-secrets/serve.conf [--max-context N]`。然而不同 AtlasInfer 模型在 KV 量化、显存池化、流式主机 KV、外置 PLE 表及热缓存上限上存在**互斥的架构差异**：
   - **Muse Glimmer 1.5 30B NVFP4（`MuseGlimmerForCausalLM`）**：单文件 v4（`17.98 GiB`），52 层 Dense（39 SWA + 13 Global-NoPE），无外置 PLE。`C=6 / 512K` 使用未封口 `nvfp4` KV + **CUDA VMM 动态池化**（`kv-page-budget = 6656` MiB，~1.8M 池化 tokens），固定流式 KV 占 RAM 为 `0 MiB`，在 64 GiB RAM 宿主机上最适合配 **`16 GiB` RAM 热 KV + `64 GiB` SSD 持久化 KV**（实测显存 `29,927 / 32,607 MiB`、峰值 RSS `17.42 GiB`、0 Swap，形成 `1 : 2.5 : 10` 三层金字塔；活体完成 1,692 题公开精度基线认证：HumanEval `96.95%` / HumanEval+ `92.07%` / MBPP `92.33%` / MBPP+ `76.19%` / LiveCodeBench lite `74.00%` / BFCL v3 AST `91.80%`）。
   - **Qwen4-35B-A3B NVFP4（`Qwen4ExpForCausalLM`）**：v3 主权重（`20.94 GiB`）+ 同目录 `38.15 GiB` 外置 `O_DIRECT` BF16 PLE 表，40 层混合 MoE（30 GDN + 10 QSA）。不支持 `kv-page-budget`，而是依赖 `rk8v4` KV + `qsa-indexer-dtype = int8` + **主机流式稀疏 KV**（`kv-resident = auto`，锁定 **`24.5 GiB` 主机 RAM**，提供 `3,145,728` 槽位，实测显存 `30,968 / 32,607 MiB`）。因此在同一台 64 GiB RAM 宿主机上，热 KV 缓存必须**受安全上限封顶至 `8 GiB` RAM + `64 GiB` SSD**（峰值 RSS ~`36 GiB`，0 Swap），若误配 Muse 的 `16 GiB` 或误传 `kv-page-budget` 将触发启动失败或宿主机 Swap 抖动。
2. **手工拼装配置门槛高、易踩安全与参数坑**：用户目前必须手动编写宿主 `0600` Layer-2 调优文件、手动配置 `:ro` 挂载 `/run/atlasinfer/tuning.conf` 与 `env.ATLASINFER_SECRET_CONFIG`、手动创建独立 `0700` `/cache` 目录、并手工构造大段 `PUT /admin/engines` JSON。
3. **缺少统一的配置规范与 CLI 导入入口**：云端上游已有 `cloud_presets.json` 内置预设，但本地 AtlasInfer 引擎缺少对等的内置分模型典配目录（`atlasinfer_presets.json`）、硬件感知三层内存规划器及 `atlasfabric preset ...` CLI 命令。

---

## 2. 需求总览矩阵

| 需求 ID | 域 | 需求摘要 | 验收要点 |
|---|---|---|---|
| **REQ-AF-PRESET-01** | 预置目录 | 在网关包内内置 `atlasinfer_presets.json`（与 `cloud_presets.json` 同级），按模型族与场景预置不同模型的典型配置；首期预置 **Muse Glimmer 1.5（4 档）**与 **Qwen4-35B-A3B（4 档）** | 每个模型有且仅有 1 个 `recommended=true` 默认典配；Muse 与 Qwen4 专属参数严格区分、不得混用 |
| **REQ-AF-PRESET-02** | 配置规范 | 冻结 `schema_version: 1` 典配规范（见 [preset-config-spec.md](./preset-config-spec.md)），含三层优先级（`--profile` < Layer-2 `tuning.conf` < `/run/af-secrets/serve.conf`）、允许键白名单、禁止键黑名单与模型能力矩阵校验 | 含 `admin-token`/`api-key`/`host`/`port` 等越权键或跨模型不兼容键一律 fail-closed 拒绝 |
| **REQ-AF-PRESET-03** | 资源规划 | 内置端侧三层内存（VRAM : RAM : SSD）确定性规划算法（`R_hot_kv = clamp(min(R_safe_ceiling, R_workload_demand), 2048, max)`，目标工作站金字塔 `1 : 2.5 : 10`，零 Swap 不变量） | 自动识别宿主机 RAM 或接收 `--ram-gib`；32 GiB RAM 下拒绝 Qwen4 512K 流式典配并引导切换 32K 全显存典配 |
| **REQ-AF-PRESET-04** | 安全落盘 | 由网关/CLI 在 `<root>/presets/engines/<engine_id>.conf`（或用户指定安全路径）原子写出 `0600` 非符号链接 `tuning.conf`，只读挂载 `/run/atlasinfer/tuning.conf` 并设置 `ATLASINFER_SECRET_CONFIG`，与 `/run/af-secrets/serve.conf` 职责严格分离 | `O_NOFOLLOW`、`fsync`、`os.replace`、`lstat` 验证常规文件且 `0600`；`docker inspect` 零明文令牌；引擎移除时清理受管 `tuning.conf` |
| **REQ-AF-PRESET-05** | 持久化 SSD | 典配声明 `disk-kv-gib > 0` 时自动挂载独立 `0700` 宿主机 `/cache` 目录（禁止与只读模型目录嵌套），容器内统一使用 `/cache/spill` 与 `--disk-kv-restore` / `--disk-kv-async` | 双模型各自独立子目录（如 `muse-glimmer-1.5` 与 `qwen4-35b`），单机多模型热切换互不污染且跨重启秒级恢复 |
| **REQ-AF-PRESET-06** | CLI 命令 | 新增 `atlasfabric preset <list\|show\|plan\|validate\|render\|import>` 子命令组（Node 启动器直通至 Python 网关入口，与 `config`/`init`/`tray`/`open` 同构） | 支持 `--json` 机器可读输出、默认 `--dry-run` 零副作用预览、`--apply` 走 CAS `PUT /admin/engines` 与 K11 别名冲突检查 |
| **REQ-AF-PRESET-07** | 网关 API | 新增 4 个 AF 原生只读/导入管理端点（`/admin/engines/presets*`）并同步登记至 `docs/architecture/af-native-api-contract.md` | 写端点强制 `_guard_local`、CAS `expected_revision`、K11 别名冲突门禁与资产路径/SHA-256 校验；读端点带 `Cache-Control: no-store` |
| **REQ-AF-PRESET-08** | 控制台与脱敏 | 在 `#/local` 新建/编辑本地引擎抽屉中提供「导入模型典配」下拉选择与 VRAM/RAM/SSD 预估卡片（不新增第 7 个侧栏工作台）；单测 fixture 严格脱敏 | 单测用例使用合成 `example-model` 典配（遵守 `CLAUDE.md` fixture 脱敏红线），产品内建 `atlasinfer_presets.json` 承载预置真实模型典配（与 `cloud_presets.json` 一致） |

---

## 3. 与现有 AtlasFabric 架构的兼容性与治理边界

1. **零破坏存量引擎与配置**：
   - 未启用典配的既有 `engines.json` 条目完全保持原样运行；
   - `preset import` 生成的 `engines.json` 声明完全复用 `0.1.78` 既有 `engines.py` 容器发射管线（`managed_adapter: "atlasinfer"`、`volumes`、`env.ATLASINFER_SECRET_CONFIG`、`params.ctx_size`、`occupancy_policy`、`gpu_role: "exclusive"`），**无需更改容器只读基线或令牌隔离模型**。
2. **与双机协同机制 v2.1 对齐**：
   - 本 PR 仅落 `docs/sdd/2027-01-02-atlasinfer-model-presets-and-cli/**`，不占 `packages/**` 实现线；
   - 后续由 AF 实现线认领落地时，按 `CLAUDE.md` 规范补齐 `af-native-api-contract.md` 登载、`test_af_native_contract.py` 双向检查、pytest + `node --test` + `product-e2e` 以及 4 处 patch 版本位与双 `CHANGELOG.md`。
3. **配套文档索引**：
   - 配置与三层内存配比规范：[preset-config-spec.md](./preset-config-spec.md)
   - CLI 命令与网关 HTTP API 契约：[cli-and-api-contract.md](./cli-and-api-contract.md)
   - 预置分模型典配目录原件（可直接入库）：[atlasinfer_presets.v1.json](./atlasinfer_presets.v1.json)

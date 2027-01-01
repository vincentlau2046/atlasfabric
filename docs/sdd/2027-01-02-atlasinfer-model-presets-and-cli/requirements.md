# AtlasInfer 分模型全长上下文 Coding Agent 内置典配、配置规范与 CLI 导入需求提案

> **文档性质**：纯文档需求、配置规范、CLI/API 契约与预置典配目录提案（docs-only，零代码改动、零版本位变更，不触碰 `packages/**` / `scripts/**` / `af-native-api-contract.md`，供整体层 `altasfabric-review` 与跨端交接面 `fabric-main` 评审与后续实现线接手）。
>
> **AtlasFabric 基线**：`origin/main@90a66f7`（`v0.1.78`，P1–P4 本地推理受管容器与 9 字段只读 RSI 诊断均已上线实测）。
>
> **核心定位与硬约束**：面向单卡端侧 **长上下文 Coding Agent（`256K / 512K / 1M`）**，**不包含任何 `32K/64K` 短序列档位**；**每个模型各自独立定义场景与硬件边界**（严禁强行对齐不同模型的 BS 或共用场景表）。全部 8 档预置典配均已在单卡 **RTX 5090 D 32 GB / 61 GiB RAM** 实机冷启、推理冒烟与 `swap_delta_mib == 0` 验证通过。

---

## 1. 背景与痛点（基于 `AtlasFabric 0.1.78 + AtlasInfer v0.2.27` 真机全长上下文实测）

在 `v0.1.72`–`v0.1.78` 落地 P2–P4 后，AtlasFabric 已能通过加固只读容器、`0600` 零明文 `serve.conf`、独占 GPU 租约与 9 字段 P4 诊断纳管 AtlasInfer。但在真实单卡 RTX 5090 D 32 GB / 61 GiB RAM 工作站同时服务 **Meta Muse Glimmer 1.5 30B NVFP4** 与 **Qwen4-35B-A3B NVFP4** 的全长上下文 Coding Agent 场景（`256K / 512K / 1M`）时，暴露出三个关键缺口：

1. **不同模型不仅架构参数互斥，连可安全落地的场景边界（BS / 流式 RAM / VMM 预算）也完全不同**：
   - **Meta Muse Glimmer 1.5 30B NVFP4（`MuseGlimmerForCausalLM`）**：单文件 v4（`17.98 GiB`，原生 1M 上下文），无外置 PLE，固定流式 KV 占 RAM 为 `0 MiB`，1M `nvfp4` KV 仅占 `3.66 GiB`。其 4 个独立实测场景为：
     - `swarm-256k-c16`（`256K × BS=16`，须设 `spec=none` 解除 DFlash2 `BS≤8` 限制并腾出 `2.4 GiB` 给 `8 GiB` VMM 池，实测 `29,680 MiB` VRAM / 余 `2,488 MiB` / ~`2.29M` 池化 / 0 Swap）；
     - **`workstation-512k-c6`（主力默认）**（`512K × BS=6`，DFlash2-7 + `6656 MiB` VMM，实测 `29,927 MiB` VRAM / 余 `2.26 GiB` / `16 GiB` RAM + `64 GiB` SSD，完成 1,692 题公开精度认证：HumanEval `96.95%` / HumanEval+ `92.07%` / MBPP `92.33%` / MBPP+ `76.19%` / LCB lite `74.00%` / BFCL v3 `91.80%`）；
     - `workstation-512k-c8`（`512K × BS=8`，DFlash2-7 并发上限 + `6144 MiB` VMM，实测 `30,082 MiB` VRAM / 余 `2,087 MiB` / 0 Swap）；
     - `monorepo-1m-c2`（`1M × BS=2`，`prefill-chunk=512` 省 `1 GiB` `mask_full` + `7680 MiB` VMM，**双路满 1M 100% 全显存常驻零换出**，实测 `29,155 MiB` VRAM / 余 `3,014 MiB` / 0 Swap）。
   - **Qwen4-35B-A3B NVFP4（`Qwen4ExpForCausalLM`）**：v3 主权重（`20.94 GiB`，原生 1M 上下文）+ 同目录 `38.15 GiB` 外置 `O_DIRECT` BF16 PLE，不支持 `kv-page-budget`，依赖 `rk8v4` + `qsa-indexer-dtype=int8` + 主机锁页流式稀疏 KV（`2.10M` 槽位约锁 `16.4 GiB` RAM，`3.15M` 槽位约锁 `24.5 GiB` RAM）。其 4 个独立实测场景为：
     - `swarm-256k-c12`（`256K × BS=12`, `kv-resident=2048`, `8 GiB` 热 KV，实测 `30,610 MiB` VRAM / 余 `1,559 MiB` / `3.15M` 槽位 / 0 Swap；*实测证明 32 GB/61 GiB 下 `BS=16` 不达安全标准：`kv-resident=4096` 压至 `32,013 MiB` VRAM 余仅 `156 MiB` 且触发 `300.8 MiB` Swap，`kv-resident=2048` 捕获 CUDA Graph OOM*）；
     - `workstation-512k-c4`（`512K × BS=4`, `kv-resident=auto`, **`16 GiB` 热 KV**，实测 `28,923 MiB` VRAM / 余 `3,246 MiB` / 0 Swap）；
     - **`workstation-512k-c6`（主力默认）**（`512K × BS=6`, `kv-resident=auto`, `8 GiB` 热 KV，实测 `30,968 MiB` VRAM / `3.15M` 槽位 / 0 Swap / 热切换 `48.1 s`）；
     - `monorepo-1m-c2`（`1M × BS=2`, `kv-resident=auto`, **`16 GiB` 热 KV**，实测 `28,919 MiB` VRAM / 余 `3,250 MiB` / 0 Swap）。
2. **手工拼装极易踩坑**：用户目前必须自行编写 `0600` Layer-2 `tuning.conf`、配置 `:ro` 挂载与 `ATLASINFER_SECRET_CONFIG`、准备隔离 `0700` `/cache`、手动测算 RAM/VRAM 安全边界并构造大段 `PUT /admin/engines` JSON。
3. **缺少与 `cloud_presets.json` 对等的本地典配目录与 CLI 命令**：亟需内置 `atlasinfer_presets.json`、统一配置规范及 `atlasfabric preset ...` CLI 与管理 API。

---

## 2. 需求总览矩阵

| 需求 ID | 域 | 需求摘要 | 验收要点 |
|---|---|---|---|
| **REQ-AF-PRESET-01** | 分模型独立预置 | 在网关包内内置 `atlasinfer_presets.json`（与 `cloud_presets.json` 同级），每个模型在 `models.<model_id>.scenarios` 中**独立定义**各自的长上下文 Coding Agent 场景（`max-context >= 262144`，零短序列） | 首期预置 Muse（`256K×16 / 512K×6 / 512K×8 / 1M×2`）与 Qwen4（`256K×12 / 512K×4 / 512K×6 / 1M×2`）共 8 档，全部经 5090 D 实测 0 Swap |
| **REQ-AF-PRESET-02** | 配置规范 | 冻结 `schema_version: 1` 配置规范（见 [preset-config-spec.md](./preset-config-spec.md)），覆盖三层优先级、允许/禁止键清单、模型能力互斥校验与 Muse DFlash2 `BS>8 ⇒ spec=none` 硬校验 | 禁止键、越界短上下文、跨模型混配键、跨模型借用场景键均 fail-closed 拒绝 |
| **REQ-AF-PRESET-03** | 三层资源规划 | 内置端侧 VRAM / RAM / SSD 确定性规划算法（`R_hot_kv = clamp(min(R_safe_ceiling, R_workload_demand), 2048, max)`，零 Swap 不变量） | 自动检测宿主机 RAM 或接收 `--ram-gib`；宿主机 RAM 不足以容纳流式 KV + 系统余量时 fail-closed 拒绝 |
| **REQ-AF-PRESET-04** | 安全落盘 | 由网关/CLI 在 `<root>/presets/engines/<engine_id>.conf` 原子写出 `0600` 非符号链接 `tuning.conf`，只读挂载 `/run/atlasinfer/tuning.conf` 并设置 `ATLASINFER_SECRET_CONFIG`，与 `/run/af-secrets/serve.conf` 职责分离 | `O_NOFOLLOW` + `fsync` + `os.replace` + `0600` 校验；`docker inspect` 零明文令牌；引擎移除时幂等清理受管 `tuning.conf` |
| **REQ-AF-PRESET-05** | 持久化 SSD | 典配启用 `disk-kv-gib > 0`（默认 `64 GiB`）时自动绑定独立 `0700` 宿主机 `/cache` 目录（严禁与只读模型目录嵌套），容器内统一使用 `/cache/spill` + `--disk-kv-restore` + `--disk-kv-async` | 双模型各自独立子目录（`muse-glimmer-1.5` 与 `qwen4-35b`），单卡热切换互不污染且跨重启复用 |
| **REQ-AF-PRESET-06** | CLI 命令 | 新增 `atlasfabric preset <list\|show\|plan\|validate\|render\|import>` 子命令组（`atlasfabric.cjs` 直通至 Python 网关入口，与 `config`/`init`/`tray`/`open` 同构） | 支持 `--json` 输出、默认 `--dry-run` 零副作用预览、`--apply` 走 CAS 与 K11 别名冲突检查 |
| **REQ-AF-PRESET-07** | 网关 API | 新增 4 条 AF 原生管理端点（`/admin/engines/presets*`）并同步登载至 `docs/architecture/af-native-api-contract.md` | 写端点强制 `_guard_local`、CAS `expected_revision`、K11 别名冲突与资产 SHA-256 校验；读端点带 `Cache-Control: no-store` |
| **REQ-AF-PRESET-08** | 控制台与脱敏 | 在 `#/local` 新建/编辑本地引擎抽屉中提供「按模型选择独立场景典配」与 VRAM/RAM/SSD 预估卡片（保持固定 6 工作台 IA）；单测 fixture 严格脱敏 | 单测用例使用合成 `example-model` 典配（符合 `CLAUDE.md` fixture 脱敏红线）；内置目录结构与 `cloud_presets.json` 对齐 |

---

## 3. 配套文档索引

- 配置规范与三层内存配比算法：[preset-config-spec.md](./preset-config-spec.md)
- CLI 命令与网关 HTTP API 契约：[cli-and-api-contract.md](./cli-and-api-contract.md)
- 预置分模型全长上下文典配目录原件：[atlasinfer_presets.v1.json](./atlasinfer_presets.v1.json)

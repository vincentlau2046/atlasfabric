# 本地推理 P1 真机缺陷修复（0.1.71）与 P2 前置安全/观测设计

2026-12-31 · 基线 `origin/main@663a57c`（`v0.1.70` + PR #259 已合入；PR #257 已按用户无 `0.3.0` 裁决关闭）· [总方案](plan.md) · [验收清单](acceptance.md) · [平台台账](../../platform-requirements.md)

---

## 1. 迁前审视（对照 `docs/architecture/migration-baseline.md` A01–A12）

| 项 | 处置 | 依据 |
| --- | --- | --- |
| A01 确定性构建与发版门 | 纳入守住 | 0.1.71 沿用双端独立构建、tar 层 SHA256 对拍与 `publish.yml` 原件直发。 |
| A02/A03 契约与路由单写口 | 纳入 | 扩展引擎声明可选 `openai_native: bool` 时保留既有 `anthropic_native` 缺省语义，不改写 IF OpenAPI 冻结面。 |
| A04/A05 UI 与隔离测试 | 保留不变 | 0.1.71 为纯网关修复与协议补齐，不破坏控制台与现有测试隔离。 |
| A06/A07 平台差异与隔离 | 纳入 | 修复 Linux `nvidia-smi` 实机查询字段与真实 Docker 停机端口核验；保持无密钥零伪造头及防伪造 `X-Atlas-*` 头剥离。 |
| A08/A09 唯一生命周期写者与真机证据 | 纳入 | 两个真机 P0 缺陷均经 RTX 5090 D / Docker 29.1.3 实测捕获，修复后须在同真机重跑 L03 五场景验证。 |
| A10/A11 依赖与测试清理 | 纳入 | 已清理 `vince-pc` 14 个遗留 `_stub_engine` 进程；新用例全部清理自建容器与临时根。 |
| A12 真实资产与安全边界 | 纳入 | 完成 M01/L01 资产登记与 P2 无明文令牌传递安全设计；具体受管引擎适配归 P2（`0.1.72`）。 |

---

## 2. `0.1.71` 实施设计：P1 真机 P0 双缺陷修复 + G4 双协议原生直通

### 2.1 修复一：`engines.py:466` `nvidia-smi` 计算占用查询字段错写（P0）

- **真机复现（RTX 5090 D / Driver 615.71.09）**：
  - `nvidia-smi --query-compute-apps=pid,uuid --format=csv,noheader` 恒返回 `exit 2: Field "uuid" is not a valid field to query.`，导致 `_probe_occupancy()` 恒返回 `None`，阻塞所有真实 Linux 受管 GPU 启动。
  - 实测正确字段为 `gpu_uuid`：`nvidia-smi --query-compute-apps=pid,gpu_uuid --format=csv,noheader` 返回 `exit 0` 及规范 `pid, GPU-...` 行。
- **修法**：将 `engines.py` 默认查询参数改为 `--query-compute-apps=pid,gpu_uuid`，补 TDD 回归断言锁死该 CLI 参数；其余 `device.py` / `device_contract.py` 查询已全仓核实无同类错误。

### 2.2 修复二：`device_contract.py:597` 停机容器端口核验未回查 `HostConfig.PortBindings`（P0）

- **真机复现（Docker Engine 29.1.3）**：
  - 真实容器停止后（`State.Running == false`），`docker inspect` 会将运行时 `NetworkSettings.Ports` 清空为 `{}`，仅保留静态配置 `HostConfig.PortBindings["<cport>/tcp"] = [{"HostIp": "...", "HostPort": "<hport>"}]`。
  - `inspect_payload_verdict(..., require_running=False)` 仍强制从 `NetworkSettings.Ports` 取非空绑定，导致合法受管容器在 `stop()` / `reconcile()` 退场复核时恒报 `409 pending_reclaim（目标端口绑定缺失/空）`，无法完成删除与租约释放。
- **修法**：
  - `require_running=True`（或 `State.Running is True`）：保持严格核验运行时 `NetworkSettings.Ports[f"{container_port}/tcp"]`；
  - `require_running=False` 且 `State.Running is False`：仍校验 `NetworkSettings.Ports` 必须为 `dict`（防畸形绕过），当运行时 `NetworkSettings.Ports` 中目标键缺失或为空时，回查 `HostConfig.PortBindings`（须为 `dict` 且目标键为非空绑定列表、每项为 `dict` 且含合法数字 `HostPort` 且包含 `str(host_port)`）；若两处均缺失/畸形/端口不符，仍严格 `raise ValueError`（fail-closed 不降级）。

### 2.3 修复三（G4 / Issue #21 完整闭环）：双协议原生本地引擎直通与防伪造头回归

- **背景**：AtlasInfer 与 `llama-server` 均原生同时提供 OpenAI `/v1/chat/completions` 与 Anthropic `/v1/messages`。既有 `engines.json` 仅支持单一布尔 `anthropic_native`：`True` 会把 `/v1/chat/completions` 反向桥接到 `/v1/messages`，`False` 会把 `/v1/messages` 正向桥接到 `/v1/chat/completions`，双协议原生引擎无法两端无损直通。
- **设计**：
  - 在 `engine_handlers.py` 引擎配置校验中增加可选布尔字段 `openai_native`（非 bool 拒绝，缺省为 `None`）；
  - 在 `server.py` 与 `pools_http.py` 本地引擎转发分支统一规则：
    - `anthropic_native=True` 且 `openai_native=True`：`/v1/chat/completions` 与 `/v1/messages` 均**原生直通**（`bridge=False`），无损透传双方协议字段；
    - 缺省或 `openai_native` 未设为 `True`：完全保持原有语义（`anthropic_native=True` 时 Chat 走反向桥，`anthropic_native=False` 时 Messages 走正向桥），零破坏回归。
  - **安全与无密钥回归钉死**：新增单元与 HTTP 集成测试覆盖直路与池路——① 无密钥本地引擎（`api_key=""`）在 `/v1/messages` 与 `/v1/chat/completions` 下均**零发送** `x-api-key` / `Authorization` 头；② 外部客户端携带的伪造 `X-Atlas-Rsi-Probe`、`X-Atlas-Admin-Token` 头在直路与池路转发中**绝不透传**至上游引擎。

---

## 3. P2 管理令牌独立安全设计（`0.1.72` 实施前置）

针对 PR #259 整体层必修①（`docker run -e` 会将令牌明文暴露于 `docker inspect Config.Env` 及宿主命令行参数），确立 P2 AtlasInfer 受管适配器的无明文令牌传递契约：

1. **凭据生成与存放**：AtlasFabric 为每个受管 AtlasInfer 实例在 `<root>/secrets/engines/<instance_id>.conf`（目录 `0700`，文件 `0600`，常规文件、拒符号链接）写入随机 64-hex `admin-token = <token>`（以及端口绑定项）。
2. **只读文件注入（零 `-e`、零 `--admin-token`）**：发射容器时通过 `--mount type=bind,src=<realpath>,dst=/run/af-secrets/serve.conf,readonly` 与 `--config /run/af-secrets/serve.conf` 传入（利用已静态核实的 `atlasinfer-serve --config FILE` 原生能力）。容器内 `/usr/local/bin/atlasinfer-entrypoint` 透传附加参数，**不传递 `-e ATLASINFER_ADMIN_TOKEN`**，确保 `docker inspect Config.Cmd`、`docker inspect Config.Env` 与宿主 `ps` 均零明文令牌。
3. **Fail-closed 与清理**：启动前核验凭据文件为常规文件、权限 `0600`、属主为当前 UID；容器确认退场且租约释放后原子删除临时发射凭据文件（凭据哈希/引用按既有 secrets 规范脱敏管理）。
4. **P2 实机验收门**：P2 实施时在真实 `atlasinfer:0.2.26-sm120a` 容器上核实：① 带有效令牌调用 `:admin` 写接口返回 200/合法状态，无令牌或错令牌返回 401；② `docker inspect` 全量 JSON 与宿主 `ps` 中均零命中测试令牌串。

---

## 4. Linux 工作站桌面进程占用与 R4c-c Darwin 观测决策

- **Linux 工作站实测（Driver `615.71.09` / Wayland）**：桌面 GUI 进程（Chrome、GNOME Text Editor、xdg-desktop-portal-gnome、Electron GPU 进程等，单进程 12–221 MiB）会出现在 `nvidia-smi --query-compute-apps=pid,gpu_uuid`。`0.1.71` 默认维持 fail-closed 不降级安全边界；P2（`0.1.72`）设计显式可审计的占用判定策略（按进程名/显存阈值或显式工作站基线配置区分桌面图形上下文与推理计算进程，**绝不静默放行未知大显存计算任务**）。
- **R4c-c Darwin 统一内存观测结论**：2026-12-31 在 Apple M3 Pro（36 GiB，`MTL0 28753 MiB`）实测证实，无特权 `footprint -p <PID>` 可直接采集同 UID 进程的 `Owned physical footprint (unmapped) (graphics)` 与 `IOAccelerator (graphics)`，配合 `ps -A -o pid,pgid,lstart` 进程组清零核验，构成可复核的实例/代级释放观测候选源。`0.1.71` 保持 Darwin 受管声明 fail-closed 边界不变，将 `footprint` + `pgid` 释放读器实现与 M02/M03 实机验收纳入 P2 Mac 受管适配（`0.1.72`）。

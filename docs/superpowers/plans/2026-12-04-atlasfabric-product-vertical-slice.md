# AtlasFabric 0.1.1 产品纵切实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付第一条真实端到端纵切——一份未发布候选包（`@atlaswork/atlasfabric@0.1.1-rc.1` tarball），Mac 与 Ubuntu 从它安装、启动自带网关、打开自带控制台、经网关完成 agent 推理请求，全程不依赖旧 IFF。

**Architecture:** Node 零依赖启动器 `bin/atlasfabric.cjs` 选平台运行时并管理实例生命周期；stdlib-only Python 网关（`atlasfabric_gateway`）提供管理 API（CAS 配置服务）、双协议推理代理（流式透传）、请求日志（SQLite）与单文件控制台同源伺服；`scripts/build-product.mjs` 装配双平台 python-build-standalone 运行时并 `npm pack` 单一候选 tarball。

**Tech Stack:** Node ≥22（启动器，stdlib node:test）、CPython 3.11.18（python-build-standalone 20261026，stdlib-only 网关）、Vite/React 19 + Vitest（控制台）、bash+curl（验收 harness）。

**Spec:** `docs/architecture/atlasfabric-0.1.1-product-delivery.md`（总体方案）；本计划实现其阶段②（第一条端到端链路）并搭出阶段⑤的包装配骨架。`.47` 是行为/能力基线，**不照抄代码**；完整能力迁移（模型池、引擎生命周期、六区壳）是后续计划，不进本切片。

## Global Constraints

- 基线（双口径，2026-12-04 评审落定）：能力主张锚 `v7.12.47`（= 288758a）；代码源 = 冻结 main `8c9f490`；冻结例外缺陷修正（#141/#153 anthropic sanitize、pack_handlers 状态码）按缺陷修正纳入——不把已修复缺陷带进 0.1.1；不吸收 `.48`。
- 发布：本轮**不发 npm**；候选版本 `0.1.1-rc.1`；`0.1.1` 只留给用户批准的正式首发。
- 隔离：e2e 用临时 HOME / 临时 npm prefix / 测试端口 9185（网关）、9186（桩上游）；**不触碰 vince-pc 生产树、不启停任何运行中服务**；Ubuntu 验收只在 `~/projects/atlasfabric` 工作区内的隔离目录。
- 包：单一 `.tgz` 内含 `darwin-arm64` + `linux-x64` 双运行时；python-build-standalone `20261026` `cpython-3.11.18` `install_only_stripped`，SHA256 `f3e1cd83a7f1d70e58b0d69102c18bd6867d2f973068dc5cbfd5822e445c66df`（darwin）/ `17c4978a36c496dc53c08899ef8dad1ad2734f6325f08d6033a1e66419e0af26`（linux）。
- 网关：本轮 stdlib-only Python；Node 启动器零运行时依赖；`engines.node >=22`。
- 端口：产品默认 9200（可显式覆盖）；占用报错退出，不改号。
- 数据根：默认 `~/.atlasfabric`（`ATLASFABRIC_HOME` 覆盖）；**显式忽略** `IFF_STATE_DIR`/`MACFABRIC_STATE_DIR`/`IFF_MODELS_DIR`/`MACFABRIC_MODELS_DIR`/`IFF_DATA_DIR`。
- 质量：每任务 TDD RED→GREEN；`npm test`（vitest）全量绿 + gateway unittest 绿 + e2e 绿；不吞退出码（管道取 `$?`）。
- 红线：token 内容永不打印/入库；fixture/示例不含真实模型名、价格、provider 组合、密钥、端口 8999/8007。
- 提交：conventional commits，尾行 `Co-Authored-By: Claude Code <noreply@anthropic.com>`；一切经 PR（本分支为 `feat/product-runtime-install`，切片完成统一开 PR）。

## Review Focus

1. **旧环境变量泄漏**：用户机器上 `IFF_STATE_DIR` 等已指向旧系统——AF 必须仍用 `~/.atlasfabric`。→ Task 2 单测（哨兵 env）+ Task 7 harness 哨兵断言。
2. **任意 CWD 启动**：全局安装后从任意目录跑 `atlasfabric`。→ Task 7 从临时目录执行。
3. **端口被外部进程占用**：报错退出（exit 3），不改号、不杀占用者。→ Task 4 单测 + Task 7 复验。
4. **上游异常**：非 JSON、5xx、SSE 中途断流——透传/映射语义明确，不让网关挂死。→ Task 3 三个单测 + Task 7 桩覆盖。
5. **配置损坏/半写**：截断 JSON、并发写——fail-closed 报错，不以空配置启动。→ Task 2 测试。
6. **并发管理写**：两个编辑方同 revision——后写者 409，不静默覆盖。→ Task 2 CAS 测试。

---

### Task 1: 仓内重排——UI kit 内部化 + 产品包骨架

**Files:**
- Modify: `packages/atlasfabric/package.json`（name → `@atlaswork/ui-kit`，加 `"private": true`）
- Create: `packages/product/package.json`、`packages/product/CHANGELOG.md`、`packages/product/README.md`
- Modify: `packages/console/package.json`（dep `@atlaswork/atlasfabric` → `@atlaswork/atlasfabric-console` 的 workspace 依赖改指 `@atlaswork/ui-kit`）
- Modify: `packages/console/src/features/{anomaly,connect,deploy,packs,security,settings,usage,wizard}/*.tsx`（import 源改 `@atlaswork/ui-kit`）
- Modify: `.gitignore`（+ `packages/product/vendor/`、`packages/product/console/`、`.product-cache/`、`packages/console/tsconfig.tsbuildinfo`）

**Interfaces:**
- Produces: workspace `@atlaswork/atlasfabric` = 产品包占位（version `0.1.1-rc.1`，`"private": true`，`bin: {"atlasfabric": "./bin/atlasfabric.cjs"}`，`files: ["bin","gateway","console","vendor","README.md","CHANGELOG.md"]`，零 dependencies）；`@atlaswork/ui-kit` 保持既有导出（`./src/index.ts` 等）不变。
- 提交含文档：`docs/architecture/atlasfabric-0.1.1-product-delivery.md` 与本计划文件。

- [ ] **Step 1（RED）**：改 `packages/console/src/features/anomaly/AnomalyPanel.tsx` 首个 import 为 `from "@atlaswork/ui-kit"`，运行 `npm test -w @atlaswork/console -- AnomalyPanel` → FAIL（Cannot find package '@atlaswork/ui-kit'）。
- [ ] **Step 2**：完成全部改名（ui-kit package.json、console dep、8 个面板 import），`npm install` 刷新 lockfile。
- [ ] **Step 3（GREEN）**：`npm test > "$CLAUDE_JOB_DIR/tmp/t1.log" 2>&1; echo EXIT=$?` → EXIT=0，41 文件 441+ 用例全绿。
- [ ] **Step 4**：`node -e "console.log(require('./packages/product/package.json').name)"` 输出 `@atlaswork/atlasfabric`。
- [ ] **Step 5**：提交 `feat(product): 产品包骨架——UI kit 内部化为 @atlaswork/ui-kit`（含两份 docs 与 .gitignore）。

### Task 2: 网关配置服务——CAS、单写者、环境隔离

**Files:**
- Create: `packages/product/gateway/atlasfabric_gateway/__init__.py`（`__version__ = "0.1.1rc1"`）、`config.py`、`locking.py`
- Create: `packages/product/gateway/tests/test_config.py`、`test_locking.py`、`test_env_isolation.py`

**Interfaces:**
- Produces（后续任务消费，签名钉死）：
  - `config.load_root(root: Path) -> None`——创建 `config/ secrets/ data/ logs/`；`config/*.json` 截断/损坏 → `ConfigError`（fail-closed）。
  - `config.read_upstreams(root) -> dict`（形态 `{"revision": int, "upstreams": {id: {"base_url": str, "api_key": str, "models": [str]}}}`）；`config.write_upstreams(root, next_map: dict, expected_revision: int) -> int`（新 revision；不匹配 → `RevisionConflict(current_revision)`；原子写：tmp + `os.replace`；未知字段保留在 `*_extra` 键）。
  - `config.read_keys(root) / write_keys(root, keys: list[dict], expected_revision: int) -> int`（同 CAS；明文存 `config/keys.json`，文件 0600）。
  - `locking.acquire(root) -> LockHandle`（`gateway.lock` O_EXCL，内容 `{"pid","token","port","version","started_at"}`；持锁进程死亡 → 可接管；`locking.release(h)`）。
  - 根解析：`--root` > `ATLASFABRIC_HOME` > `~/.atlasfabric`；**其余 env 一概不读**。
- 测试命令：`uv run --python 3.11 -- python -m unittest discover -s packages/product/gateway/tests -t packages/product/gateway`（Mac 开发用；Ubuntu 端用包内运行时跑，见 Task 8）。

- [ ] **Step 1（RED）**：`test_config.py::test_revision_conflict`（写 revision=1 时传 expected_revision=0 → `RevisionConflict.current_revision == 1`）、`test_truncated_json_fail_closed`（写入截断 JSON 后 `load_root` → `ConfigError`）、`test_unknown_fields_preserved`（上游含未知键 `future_field` 后读回仍在）、`test_keys_file_permissions`（`(root/"config/keys.json").stat().st_mode & 0o777 == 0o600`）。运行 → FAIL（module 不存在）。
- [ ] **Step 2（GREEN）**：实现 `config.py` + `locking.py` 最小量。
- [ ] **Step 3（RED→GREEN）**：`test_env_isolation.py::test_legacy_env_ignored`——`env["IFF_STATE_DIR"]=str(sentinel)` 且 `HOME=tmp` 下默认根解析为 `tmp/.atlasfabric`，sentinel 目录保持不存在；`test_lock_takeover_after_dead_pid`——lock 文件写入死 pid（`os.fork` 不可用则以 `pid=2**22` 探测）→ `acquire` 成功接管。
- [ ] **Step 4**：全 gateway unittest 绿 + `npm test` 仍绿。
- [ ] **Step 5**：提交 `feat(product): 网关配置服务——CAS 修订、单写者锁、环境隔离`。

### Task 3: 网关 HTTP 面——管理 API、双协议代理、流式、请求日志

**Files:**
- Create: `packages/product/gateway/atlasfabric_gateway/server.py`、`proxy.py`、`requestlog.py`、`__main__.py`
- Create: `packages/product/gateway/tests/test_http_admin.py`、`test_proxy.py`、`test_requestlog.py`

**Interfaces:**
- Produces（路由表，Task 4/5/7 依赖）：
  - `GET /healthz` → `200 {"ok": true}`；`GET /api/status` → `{"name":"atlasfabric","version",...,"upstreams":N,"requests_total":N,"lock_token":...}`。
  - `GET /admin/upstreams`、`PUT /admin/upstreams`（body `{"expected_revision":N,"upstreams":{...}}` → `200 {"revision":N+1}` | `409 {"error":"revision_conflict","current_revision":N}` | `400 {"error":"invalid_config","issues":[...]}`；校验：id 非空、base_url http(s)、models 非空列表）。
  - `GET/PUT /admin/keys`（同 CAS；PUT 后新 key 立即可用于推理鉴权）。
  - `POST /v1/chat/completions`、`POST /v1/messages`——`Authorization: Bearer <key>`（未知 key → `401 {"error":"invalid_api_key"}`）；按 body.model 路由到 models 列表含它的上游（无 → `404 {"error":"no_route","model":...}`）；转发 `{base_url}/v1/chat/completions`（OpenAI：`Authorization: Bearer <upstream key>`）或 `{base_url}/v1/messages`（Anthropic：`x-api-key` + `anthropic-version: 2023-06-01`）；`stream:true` 时逐 8KB 块透传 SSE（含 `data: [DONE]`）；上游非 2xx → 原状态码 + 原体透传；上游连接失败 → `502 {"error":"upstream_unreachable"}`；上游 5xx 非 JSON → 透传。
  - `GET /api/requests?limit=50` → `{"requests":[{ts,route,model,upstream,status,duration_ms,request_bytes,response_bytes}...]}`（SQLite `data/requests.db`，**无请求体/无密钥**）。
  - `__main__.py`：`python -m atlasfabric_gateway --root R --host 127.0.0.1 --port P`；端口占用 → stderr 明确报错 + exit 3；启动即 `load_root` + `acquire`（复用 Task 2）。
- 桩上游（测试内嵌）：`tests/_stub.py` 起 `ThreadingHTTPServer`，可编程返回 JSON / SSE 序列 / 5xx / 中途断流。

- [ ] **Step 1（RED）**：`test_http_admin.py`——`test_put_revision_conflict_409`、`test_put_invalid_url_400`、`test_admin_full_set_replace`；`test_proxy.py`——`test_no_route_404`、`test_invalid_key_401`、`test_stream_passthrough_chunks`（桩按 3 块发 SSE，客户端收到的字节序与块边界一致）、`test_upstream_5xx_passthrough`、`test_upstream_unreachable_502`、`test_sse_midstream_abort`（桩中途关连接 → 网关响应终止，进程不挂）；`test_requestlog.py::test_rows_recorded_without_bodies`（3 次请求后 rows≥3，字段无 body/key 列）。运行 → FAIL。
- [ ] **Step 2（GREEN）**：实现 `server.py`/`proxy.py`/`requestlog.py`/`__main__.py` 最小量（`ThreadingHTTPServer` + `urllib.request`；SSE 用 `Content-Type` 原样 + chunk 写回 + `flush`）。
- [ ] **Step 3**：gateway unittest 全绿 + `npm test` 仍绿。
- [ ] **Step 4**：提交 `feat(product): 网关 HTTP 面——CAS 管理 API、双协议流式代理、请求日志`。

### Task 4: Node 启动器——start/status/stop/doctor

**Files:**
- Create: `packages/product/bin/atlasfabric.cjs`、`packages/product/bin/lib.cjs`
- Create: `packages/product/bin/lib.test.cjs`、`packages/product/bin/spawn.test.cjs`

**Interfaces:**
- Consumes: Task 3 的 `python -m atlasfabric_gateway`、`/healthz`、`/api/status.lock_token`、`gateway.lock`。
- Produces: `atlasfabric start [--port N] [--root R]`——启动后台网关、≤15s 轮询 `/healthz`、成功打印 JSON `{"console_url":"http://127.0.0.1:P/","api_url":"http://127.0.0.1:P/v1","pid":N,"root":R,"port":P}`；失败 exit≠0 + stderr 诊断。`status` → JSON 或 `stopped`。`stop`——核验 lock_token 后 SIGTERM，10s 后 SIGKILL，只动本实例。`doctor`——只读打印平台/运行时/根/端口占用检查。平台映射：`darwin+arm64→atlasfabric-runtime-darwin-arm64`、`linux+x64→atlasfabric-runtime-linux-x64`，其余 → 明确错误 exit 2。
- 测试命令：`node --test packages/product/bin/`（Mac 开发；Task 8 用包内运行时全链）。

- [ ] **Step 1（RED）**：`lib.test.cjs`——`test_pick_runtime_known_platforms`、`test_pick_runtime_unknown_errors`、`test_build_start_args`（含 `--root/--host/--port` 顺序与值）；`spawn.test.cjs`——`test_port_conflict_exit_3`（先起一个占 9187 的 node net server，再 `start --port 9187` → exit 3、stderr 含 `address already in use` 语义、**不**改用其他端口）、`test_start_status_stop_roundtrip`（真实 python `-m atlasfabric_gateway` 于临时根 + 端口 9188：start JSON → status `running` → stop → status `stopped`）。运行 → FAIL。
- [ ] **Step 2（GREEN）**：实现 lib.cjs（纯函数）+ atlasfabric.cjs（子命令分发、`spawn` 运行时 python、`detach: true` 后台化、healthz 轮询）。
- [ ] **Step 3**：`node --test` 全绿 + `npm test` 仍绿。
- [ ] **Step 4**：提交 `feat(product): 零依赖启动器——start/status/stop/doctor 与单实例锁`。

### Task 5: 控制台产品页——状态、上游管理、请求试验台

**Files:**
- Modify: `packages/console/src/App.tsx`（骨架 → 产品页组合）、`packages/console/src/App.test.tsx`（heading 契约改 `AtlasFabric Console`，保留 `dist-version` footer 契约）
- Create: `packages/console/src/features/product/ProductPage.tsx`、`StatusCard.tsx`、`UpstreamsCard.tsx`、`TryCard.tsx`
- Test: `packages/console/src/features/product/ProductPage.test.tsx`

**Interfaces:**
- Consumes: Task 3 路由（`/api/status`、`/admin/upstreams` GET/PUT CAS、`/api/requests`、`/v1/chat/completions`）；`@atlaswork/ui-kit` 组件与 token。
- Produces: 单页产品控制台（六区壳是后续阶段，不在本切片）：StatusCard（version/root/upstreams 数/请求数，5s 轮询）、UpstreamsCard（列表 + 新增表单 base_url/key/models，保存 = GET 读 revision → PUT 全集 + expected_revision，409 时提示刷新重试）、TryCard（model + prompt → 非流式 POST `/v1/chat/completions`，展示响应文本与错误）。
- i18n/文案：界面中文，示例模型名用 `demo-model` 等合成名（脱敏红线）。

- [ ] **Step 1（RED）**：`ProductPage.test.tsx`——`test_status_card_renders_fields`（mock `/api/status`）、`test_upstream_save_sends_full_set_with_revision`（现有 1 条 revision 7，新增后 PUT body 断言 `expected_revision===7` 且 `upstreams` 含旧+新）、`test_upstream_conflict_shows_retry_hint`（409 → 界面出现「配置已被他人修改，请刷新」且不静默覆盖）、`test_try_card_streams_error surfacing`（fetch mock 500 → 显示错误态）。`App.test.tsx` 改断言 heading `AtlasFabric Console`。运行 → FAIL。
- [ ] **Step 2（GREEN）**：实现四组件 + App 组合。
- [ ] **Step 3**：`npm test` 全量绿（441+ 新增）+ `npx tsc --noEmit -p packages/console` 零输出 + `npm run lint -w @atlaswork/console` 零输出。
- [ ] **Step 4**：提交 `feat(console): 产品页——状态/上游管理/请求试验台（CAS 编辑）`。

### Task 6: 运行时装配 + npm pack 候选包

**Files:**
- Create: `scripts/build-product.mjs`
- Produces: `.product-cache/atlasfabric-0.1.1-rc.1.tgz` + stderr 摘要（tarball 路径、SHA256、字节数）。

**Interfaces:**
- Consumes: Task 3 gateway 源、Task 4 bin、Task 5 console 构建、Global Constraints 的两个运行时 tarball + SHA256。
- 步骤（脚本内）：① `npm run build -w @atlaswork/console` → 拷 `packages/console/dist/index.html` → `packages/product/console/index.html`；② 下载两个 python tarball 到 `.product-cache/`（已存在则跳过）并 sha256 校验 → 解包到 `packages/product/vendor/atlasfabric-runtime-{darwin-arm64,linux-x64}/python/`，拷 `gateway/atlasfabric_gateway/` 到各 `runtime/gateway/`，写 `runtime/VERSION`（含 python 版本、tarball SHA 短码、装配时间）；③ 清 `__pycache__`；④ `npm pack --pack-destination .product-cache -w @atlaswork/product`；⑤ 白名单审计：列 tar 清单，断言含 `bin/atlasfabric.cjs`、`console/index.html`、两个 `vendor/*/python/bin/python3*`，且**不含** `node_modules/`、`.state.db`、`*.pem`、真实密钥形态（`sk-[A-Za-z0-9]{20,}` 扫描命中即失败）。
- node 无 unzip 依赖：用系统 `tar`/`curl`（脚本内 spawn）。

- [ ] **Step 1**：写脚本；跑 `node scripts/build-product.mjs > "$CLAUDE_JOB_DIR/tmp/t6.log" 2>&1; echo EXIT=$?` → EXIT=0，日志含 tgz 路径 + SHA256 + 字节数。
- [ ] **Step 2**：审计断言全过（脚本内置，失败即 exit≠0）。
- [ ] **Step 3**：`git status --porcelain` 确认 `vendor/`、`console/`、`.product-cache/` 均被忽略。
- [ ] **Step 4**：提交 `feat(product): 双平台运行时装配与候选包构建脚本`（脚本入库，产物不入库）。

### Task 7: Mac 端 e2e 验收 harness

**Files:**
- Create: `scripts/acceptance/product-e2e.sh`、`scripts/acceptance/stub-upstream.py`
- Produces: Mac 侧阶段②验收证据（stdout 摘要：每步 PASS/FAIL，任一 FAIL exit≠0）。

**Interfaces:**
- Consumes: Task 6 tarball、Task 4 启动器、Task 3 全部路由。
- harness 步骤（全部于 `mktemp -d` 内，`set -euo pipefail` + trap 清理）：
  1. 校验 tgz SHA256 与 Task 6 输出一致；
  2. `HOME=$T/home npm_config_prefix=$T/prefix npm install -g --no-audit --no-fund --offline <tgz>`（装不上即 FAIL）；
  3. `cd $T`（**任意 CWD**）后 `$T/prefix/bin/atlasfabric start --port 9185 --root $T/home/.atlasfabric` → 解析 JSON，`curl` `/healthz` 200；
  4. 哨兵：`IFF_STATE_DIR=$T/iff-sentinel` 已导出 → 断言 `$T/iff-sentinel` 不存在；
  5. 起桩上游（`stub-upstream.py --port 9186`，确定性响应 `atlasfabric-e2e-ok`，SSE 3 块）；
  6. `PUT /admin/upstreams`（stub、models `["demo-model"]`）→ revision 2；`PUT /admin/keys`（合成 key `sk-e2e-local-0000000000000000`）；
  7. agent 请求（curl）：非流式 `/v1/chat/completions`、流式（收满 `data: [DONE]`）、`/v1/messages`、错 key → 401、未知模型 → 404；
  8. `GET /api/requests` → rows ≥ 5 且无 body 字段；
  9. `stop` → `status` = stopped → `start`（同根同口）→ `GET /admin/upstreams` revision 仍 2（持久化）；
  10. 端口冲突复验：`start --port 9185`（实例活着）→ exit 3；
  11. 打印摘要 `PRODUCT-E2E PASS`。
- 桩上游内容全部合成（脱敏红线；示例 key 为哑值）。

- [ ] **Step 1**：写 harness + 桩；跑 `bash scripts/acceptance/product-e2e.sh > "$CLAUDE_JOB_DIR/tmp/t7.log" 2>&1; echo EXIT=$?` → EXIT=0，末行 `PRODUCT-E2E PASS`。
- [ ] **Step 2**：harness 二跑（幂等，临时目录全新）仍 PASS。
- [ ] **Step 3**：提交 `test(product): Mac 端 e2e 验收 harness——安装/启动/代理/持久化/端口冲突`。

### Task 8: Ubuntu 同一制品验收

**Files:**
- Create: 无新代码；证据回填 `docs/architecture/atlasfabric-0.1.1-product-delivery.md` 修订记录。

**Interfaces:**
- Consumes: Task 7 harness（同一脚本）、Task 6 tarball、vince-pc `~/projects/atlasfabric` 工作区（用户指定 Ubuntu 主仓；**生产树 `~/inferfabric` 不进**）。

- [ ] **Step 1**：`scp` tarball 到 vince-pc `~/projects/atlasfabric/.product-cache/`；sha256 对比一致。
- [ ] **Step 2**：vince-pc 上跑同一 harness（`bash scripts/acceptance/product-e2e.sh <tgz路径>`，脚本参数化 tgz 输入），隔离 HOME/prefix/端口 9185/9186 → 末行 `PRODUCT-E2E PASS`，日志留 `~/tmp/af-product-e2e-linux.log`。
- [ ] **Step 3**：设计稿回填：阶段② Mac/Linux 两行证据（日期、tarball SHA 短码、平台、结果）。
- [ ] **Step 4**：提交 `docs(product): 阶段② 双端验收证据回填`。

## Self-Review 记录

- 覆盖：设计稿阶段②全链路（安装→启动→控制台→配置→代理→持久化→恢复）均有任务；阶段⑤的包装配骨架（Task 6 白名单审计）先行落地，完整发布门槛不在本计划（后续阶段③④⑤计划承接）。
- 类型一致：路由表/锁文件/CAS 形态在 Task 2/3/4/5/7 的 Interfaces 间逐字对齐。
- Review Focus 六项均有归属测试（见各 Task）。
- 比例：计划 ≈ 接口与验收描述，无函数体转写。

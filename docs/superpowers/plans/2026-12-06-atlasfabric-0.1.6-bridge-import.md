# AtlasFabric 0.1.6 实施计划：协议转换桥（CC-Switch 语义基线）+ 显式导入首批

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Anthropic 客户端（Claude Code 主路径）经 AF 网关使用 OpenAI-only 后端（引擎/上游）——按 CC-Switch 成熟语义做双向转换（请求/响应/SSE/错误/usage 计账）；显式导入首批把 IF 配置迁入 AF（快照预览 → 确认 → 写入）。

**Architecture:** 纯函数翻译模块 `translate.py`（stdlib-only，CC-Switch `transform.rs`+`streaming.rs` 语义移植）+ 数据面桥接挂点（engine/upstream 两段路由汇合处，per-后端 `anthropic_native` 声明）+ 导入域 `importer.py`（IF 根快照只读预览 → 确认 → CAS 写入）+ 控制台设置页导入卡。

**Tech Stack:** Python 3.11 stdlib（网关零依赖红线）；React 19/Vite/TS（控制台）。

**Spec:** docs/architecture/atlasfabric-0.1.1-product-delivery.md §5（导入语义）+ §7 v1.1.5（桥需求）+ 2026-12-06 用户裁决：**弃 IF 翻译层语义，以 CC-Switch 方案为基线，注意本地与架构适配**。

## Global Constraints

- 网关 stdlib-only Python 3.11，零第三方导入；每个 patch 版本走「实施 → 双端 e2e → 发布 → registry 三验」。
- 语义基线 = CC-Switch（farion1231/cc-switch，Rust 源只读移植语义，不搬运代码）；IF `anthropic_translate.py` 仅作行为对照，不作为正确性依据。
- fixture 全合成凭据；真实 IF 根只在用户机器上由用户指定路径，工具只读、绝不打印密钥值。
- cloud 域不在桥内（per-protocol base 即显式协议声明）；`state.db`/运行时状态不迁；导入不写源。

## Review Focus

- 非 Anthropic 结构的 `/v1/messages` 请求（缺 system/max_tokens、content 为裸字符串数组混杂）→ 转换不得崩，字段缺省如实。
- 上游中途断流 / SSE 中段 error 帧 → 客户端必须收到 `event: error`，不得伪装成功终止（message_delta+message_stop 只在成功路径发）。
- usage 三桶恒等：`input + cache_read + cache_creation == prompt_tokens`（inclusive 上游）；桩 0 中转（显式 0 视为未上报）继续向后找。
- 重复 finish_reason chunk（kimi 系）→ 只发一个 message_delta；`[DONE]` 为终态，其后字节不读不发。
- 导入同源重复 → 无副本（指纹幂等）；鉴权域（keys）重导替换不跳过；冲突（同名不同值）必须显式 overwrite。

---

### Task 1: translate.py — CC-Switch 语义移植（纯函数 + SSE 事件机）

**Files:**
- Create: `packages/product/gateway/atlasfabric_gateway/translate.py`
- Test: `packages/product/gateway/tests/test_translate.py`

**Interfaces:**
- Produces: `anthropic_to_openai(body: dict, preserve_reasoning_content: bool = False) -> dict`；`openai_to_anthropic(resp: dict, model: str = "") -> dict`；`SseToAnthropic(model: str = "")` 有状态机 `.feed(chunk: dict) -> list[tuple[str, dict]]` / `.finish() -> list[tuple[str, dict]]` / `.abort(message: str) -> list[tuple[str, dict]]`；`sse_event_bytes(event) -> bytes`；`map_upstream_error(status: int, body: bytes) -> tuple[int, dict]`（Anthropic error 信封）。

- [x] **Step 1: RED 请求转换**——billing-header 剥离（仅首行前缀 `x-anthropic-billing-header:`）；system str/数组 join；messages：text/image(base64)/tool_use/tool_result/thinking/redacted_thinking；tool_result 内容 str 透传、非 str canonical JSON（sort keys）；输出序 assistant(tool_calls)→tool 结果→user 文本；tools：BatchTool 过滤、description 缺省省略不写 null、`clean_schema`（根 schema 补 type/properties、递归去 `format:"uri"`）；tool_choice：any→required、auto/none 直映、tool→function 选择器；o-series（o1/o3/o4 前缀）→ `max_completion_tokens`；thinking budget→reasoning_effort（supports_reasoning_effort 模型）；stop_sequences→stop；stream→补 `stream_options.include_usage`；中段 system 消息降级为 user（保留首段连续 system run；tool 结果邻接保持）。
- [x] **Step 2: GREEN 实现**。
- [x] **Step 3: RED 响应转换**——envelope `{"data":{choices}}` 解包；reasoning_content→thinking；首段内联 ` Strand 剥离；content 数组段（text/output_text/thinking/refusal）+ message 级 refusal；tool_calls + 旧 function_call 兜底（arguments JSON 失败→{}）；finish_reason 映射（tool_calls/function_call→tool_use、stop→end_turn、length→max_tokens、content_filter→end_turn、未知→end_turn）+ has_tool_use 兜底；usage 三桶恒等 + 桩 0 回退链（cache_read_input_tokens→prompt_tokens_details.cached_tokens→prompt_cache_hit_tokens；cache_creation 直传→details）+ cache 字段 >0 才输出。
- [x] **Step 4: GREEN 实现**。
- [x] **Step 5: RED SSE 事件机**——message_start（首个 choice 触发、真实 usage 若在、input 扣桶）；空 reasoning_content 过滤（防块抖动）；thinking/text 块开关状态机；tool 块按上游 index 聚合：迟到启动缓冲（id/name 未到先攒 pending_args）、启动即冲刷、无限空白 ≥500 连续空白中止该 tool 块；inline  Strand 分离器（push/flush 幂等）；finish_reason 去重缓存 pending message_delta（usage 更新到最后一个）；[DONE] 终态：冲刷 inline think → 补关所有开块（stop 配对不变量）→ 发 pending message_delta → message_stop，其后不产事件；流错误路径 `abort()`：冲刷 → `event: error`（stream_error），不发终止事件；自然收尾无 [DONE]：pending delta+stop 补发（错误后不发）。
- [x] **Step 6: GREEN 实现**。
- [x] **Step 7: RED 错误映射**——`map_upstream_error`：401/403→authentication_error、429→rate_limit_error、400/404/422→invalid_request_error、5xx→api_error；body 截断 2000B、消息取上游 error.message 或原文 trim、空体明示"上游未返回错误内容"。
- [x] **Step 8: GREEN 实现**；全套件绿。

### Task 2: 数据面桥接线（server.py）

**Files:**
- Modify: `packages/product/gateway/atlasfabric_gateway/server.py`（路由 + 校验器 + 错误信封）
- Test: `packages/product/gateway/tests/test_bridge_http.py`（新建）

**Interfaces:**
- Consumes: Task 1 全部；既有 `proxy.forward` / `obs.SseUsageScanner` / `self._record/_emit/_json`。
- Produces: upstream 记录与 engine spec 可选 `anthropic_native: true`（bool 校验；缺省 false=转换）；桥接路由行为。

- [x] **Step 1: RED 校验器**——upstream/engine spec `anthropic_native` 缺省容忍、非 bool 拒绝（`anthropic_native must be a boolean`）。
- [x] **Step 2: GREEN**。
- [x] **Step 3: RED 桥路由（非流式）**——stub OpenAI 上游（`_StubUpstream` 扩展收 `/v1/chat/completions` 断言 body 形态）+ upstream 记录声明模型；`POST /v1/messages`（text 请求）→ 客户端收 Anthropic 形状（id/type/role/content/stop_reason/usage），上游收 OpenAI 形状（system 消息 + messages + max_tokens）；请求日志 route=upstream、model=原名、usage 落库。
- [x] **Step 4: GREEN**——挂点在 engine/upstream 汇合后：`path == ANTHROPIC_MESSAGES and not anthropic_native` → 转 body、`upstream_path="/v1/chat/completions"`、Bearer 头；非 SSE 响应读全（≤1MB cap）→ `openai_to_anthropic` → 200；上游非 200 → `map_upstream_error` 信封；UpstreamUnreachable → 502 信封（`type:error`）。
- [x] **Step 5: RED 桥路由（SSE）**——上游 SSE（chat.completion.chunk 流）→ 客户端收 `message_start/content_block_*/message_delta/message_stop` 事件序；usage 扫描喂 OpenAI 原始 chunk（记账不丢）；客户端断连（BrokenPipe）静默收尾。
- [x] **Step 6: GREEN**。
- [x] **Step 7: RED anthropic_native 直通**——声明 `anthropic_native: true` 的 upstream 收到 verbatim `/v1/messages` 转发（不转换）；engine 分支同款。
- [x] **Step 8: GREEN**；全套件绿。

### Task 3: 导入首批（importer.py + admin 端点 + 控制台）

**Files:**
- Create: `packages/product/gateway/atlasfabric_gateway/importer.py`
- Modify: `server.py`（两端点）、`packages/console/src/features/settings/SettingsPanel.tsx`、`packages/console/src/api/settings.ts`（或 client）、`packages/console/src/api/schema.ts`
- Test: `packages/product/gateway/tests/test_importer.py`、`packages/console/src/features/settings/SettingsPanel.import.test.tsx`

**Interfaces:**
- Produces: `preview(source: Path) -> dict`（`{source_fingerprint, upstreams: [{name, base_url, models, has_key}], keys: {count, migratable: false, note}, conflicts: [...], unparseable: [...]}`）；`apply(root: Path, source: Path, confirmed: bool, overwrite: bool) -> dict`（`{status: applied|noop|conflict, imported_upstreams, skipped, fingerprint, applied_at}`）。端点：`POST /admin/import/preview {source_path}`；`POST /admin/import/apply {source_path, confirmed, overwrite}`（写路径，受 `_guard_local`）。
- 合成 fixture：tmp IF 根（cloud_provider.yaml 假 key + security.db digest 行）。

- [x] **Step 1: RED preview**——providers → upstream 候选（name/base_url/models/has_key，key 值不进预览）；security.db api_keys 元数据计数 + `migratable: false`（digest-only 如实）；坏 YAML/坏 SQLite → unparseable；同名 AF upstream 内容不同 → conflicts；同内容 → 幂等候选；源指纹 = 文件集 sha256。
- [x] **Step 2: GREEN**。
- [x] **Step 3: RED apply**——confirmed 缺省 false→ 400 `confirmation_required`；conflicts 存在且未 overwrite → 409 `import_conflict`（零写入）；成功 → CAS 写 upstreams（revision 驱动）、`data/import_state.json` 记录指纹 + applied_at；同指纹重复 apply → `noop`（无副本）；keys 域不写入（digest 不可迁移，如实返回 note）。
- [x] **Step 4: GREEN**。
- [x] **Step 5: RED 端点 + 控制台导入卡**——端点错误契约（400/409/200）；SettingsPanel 卡：路径输入 → 预览表（计数/冲突/不可迁移提示）→ 确认导入 → 结果文案；409 展示冲突清单不自动重试。
- [x] **Step 6: GREEN**；双套件绿。

### Task 4: e2e 步骤 24/25 + 版本位

**Files:**
- Modify: `scripts/acceptance/product-e2e.sh`（stub-upstream 扩展 + 步骤 24 桥 + 步骤 25 导入合成 fixture）、`packages/product/CHANGELOG.md`、版本位 0.1.6

- [x] **Step 1: stub-upstream 增 OpenAI chat 端点**（非流式 + SSE 两种回放，含 usage chunk）。
- [x] **Step 2: 步骤 24**——upstream 声明模型 + 默认转换：/v1/messages 非流式 → Anthropic 形状断言；SSE → 事件序断言（message_start→…→message_stop）；`anthropic_native: true` upstream → verbatim 断言（stub 收到 /v1/messages）。
- [x] **Step 3: 步骤 25**——e2e 工作目录合成 IF 根（假 key fixture）→ preview 计数断言 → apply → upstreams 出现 → 重复 apply noop → 冲突 409。
- [x] **Step 4: 版本位 0.1.6 + CHANGELOG（桥 + 导入首批 + CC-Switch 基线裁决注记）**；Mac e2e 绿。

### Task 5: 终审修复通道 + 发布链

- [x] 全分支 fresh-context 终审 → Critical/Important 单轮 TDD 修复（3C+16I 全修、3M 入账延迟），Minor 入账。
- [x] 制品重建 → 双端 e2e → PR → tag v0.1.6 → Release → publish.yml → registry 三验 → 计划/台账收口。

### 发布链证据回填（2026-12-06）

- 终审修复通道：3 Critical + 16 Important 全部单轮 TDD 修复（导入域 44/44、桥域 79/79、控制台 538/538 + tsc 0 错）；3 Minor（M20/M21/M22）入账延迟。全仓网关套件 381/381 OK。
- 合入：PR #55 → main `27c46c9`；修复通道 commit `c41b0c5`（16 文件 +1508/−303）。
- 制品：合并后 main 重打（CHANGELOG 质量行修正需入包，保证「发布原件 == tag 复建 == 验收制品」SHA256 链）——`atlaswork-atlasfabric-0.1.6.tgz` sha256 `613ee4bb210455dd900226d643aad6a807f1c15285273ba0fb23549215440d25`（57941847 字节）。
- 双端 e2e（终版制品）：Mac 29 PASS 0 FAIL；Ubuntu vince-pc exit=0 29 PASS 0 FAIL（sha256sum -c OK）。
- 发布：tag `v0.1.6`（27c46c9）；Release 资产 tgz + .sha256；publish.yml run 47571143228——`npm publish --provenance` success（`+ @atlaswork/atlasfabric@0.1.6`，sigstore logIndex 4274071803），conclusion=failure 仅为 registry 复核窗传播超时（0.1.5 同款，未重发防 409 碰撞）。
- registry 三验：`npm view` 0.1.6 在库（dist.integrity sha512-CEy//A4hQH65s9N1kGlqAKEyxym9ObEEGjdZ1E7R7BStRr3UyDMcS9X3vnfIJ/CnKJhbJsCsuZAJEkfpwjwYpw==）；`npm pack` 拉取 registry 原件 sha256 与验收制品逐字节一致（见上行 613ee4bb…）；provenance 证据 sigstore logIndex 4274071803。

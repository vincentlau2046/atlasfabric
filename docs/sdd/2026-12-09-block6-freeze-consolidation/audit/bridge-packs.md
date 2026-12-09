# 块6 T1 冻结基线对标审计 — 域3 双协议桥 · 域4 能力包桥

基线：IF 冻结 `8c9f490`（对象级只读 `git -C <IF仓> show/ls-tree`，红线遵守：未 checkout/未建 worktree/未运行其代码）。被审对象：AF `origin/main`（worktree /tmp/af-b5b，e4987a3）。三态：**等价**＝语义一致；**有意差异**＝有在案用户/设计裁决（引出处）；**缺口**＝A「已实现但与基线语义不一致（0.1.17 闭合候选）」/ B「基线有而 AF 完全没有（外拆 0.1.18+）」。裁决出处检索范围：`docs/sdd/*/progress.md` + 源内 docstring 在案记录。

## 汇总

| 域 | 等价 | 有意差异 | 缺口 A | 缺口 B |
|---|---|---|---|---|
| 域3 双协议桥 | 6 | 5 | 9 | 5 |
| 域4 能力包桥 | 6 | 4 | 2 | 5 |
| 合计 | **12** | **9** | **11** | **10** |

## 域3 双协议桥（Anthropic↔OpenAI 翻译与转发）

| # | 语义点 | 判定 | IF 证据 | AF 证据 | 理由 |
|---|---|---|---|---|---|
| D3-1 | 请求翻译层（Anthropic→OpenAI） | 有意差异 | `anthropic_translate.py@8c9f490:131-155` | `translate.py:1-18,247-322` | 2026-12-06 用户裁决整体弃 IF 翻译语义、按 CC-Switch 成熟方案移植（translate.py 在案）；AF 增 billing-header 剥离/schema 清洗/o 系 effort，IF 的 `is_error`→ERROR 前缀透传（IF:92-94）与 tool_result 内 image 保真（IF:82-87）随裁决弃用——残余保真差记录在案，不回翻裁决 |
| D3-2 | 非流式响应翻译 | 有意差异 | `anthropic_translate.py:164-192` | `translate.py:407-484` | 同上裁决；AF 增 `{"data":{…}}` 信封解包、refusal、usage 三桶互斥恒等，stop 映射语义等值 |
| D3-3 | 流式翻译事件机 | 有意差异 | `anthropic_translate.py:197-323`（finish 恒成功收尾） | `translate.py:497-907` | 同上裁决；AF 为语义超集：流内错误帧/提前 EOF 不伪装成功（`translate.py:685-707`）、finish 去重、迟到启动缓冲+无限空白中止；IF 桥截断按正常终止 |
| D3-4 | 透传帧与终止信号 | 等价 | `forwarder.py:242-306`（chunked 分帧+终止块） | `server.py:2856-2880`（close-delimited，`close_connection=True`） | 帧机制不同（chunked vs 连接关闭收尾），客户端可见的 body 终止信号双方均显式，功能等价 |
| D3-5 | 首帧交付（read1） | 有意差异 | `forwarder.py:277-281`（read(8192) 定长） | `proxy.py:29-48`（read1 单次 recv） | 块3 T1 裁决（Ruling B3-4，proxy.py:30-35 在案）：小 SSE 帧即刻交付，TTFT 不失真；IF 定长读会压帧 |
| D3-6 | 云出口 User-Agent | **缺口 A** | `forwarder.py:33-36,385-412` | `proxy.py:51-66`（无 UA；实测 http.client 默认不发 UA） | IF 实证：缺 UA 被云入口边缘 CDN 判客户端签名封禁（403/1010），故云分支强制显式 UA；AF 云转发零 UA 头，同类封禁风险未继承 |
| D3-7 | 超时/流空闲/预算传导 | **缺口 A** | `forwarder.py:184-239`（LOCAL_STREAM_IDLE_TIMEOUT=300 + post-commit relax=max(remaining,idle)）；池剩余预算=socket 超时（IF `proxy/chat_handlers.py:472-490` 注释、终审 #7） | `proxy.py:52`（固定 610s）；`server.py:1632,1716`（`remaining` 参数收下不用，`proxy.forward` 不传 timeout） | IF：committed 前 connect/headers 由剩余预算保护、committed 后独立 idle（#42/#41 在案）；AF 全路径固定 610s——池 `deadline_ms`（默认 60s，`pools.py:448-449`）可被单次传输超限 10 倍，且无 post-commit idle 解耦 |
| D3-8 | 直路重试/退避 | **缺口 A**（待裁决，见注） | `forwarder.py:427-467`（云 3 次、0.5/1/2s 指数退避，429/5xx/连接错）；`forwarder.py:630-668`（本地重试链） | `server.py:2821-2834`（单次尝试，失败即 502/透传） | AF 直路（引擎/upstream/cloud）零重试零退避；池路径（fabric-*）才有动作表。注：§1.1 只裁决「直路不改投第二目标」，未裁决取消同目标重试——按 A 挂账，亦可裁决并入池语义转有意差异 |
| D3-9 | Retry-After 解析 | **缺口 A** | `forwarder.py:82-105`（整数秒+HTTP-date 双形，0..3600 钳制，终审 #12） | `server.py:1720-1727`（仅 `float(int(...))`，date 形→None→按默认 10s 同目标重试） | 部分 provider 返回 date 形；AF 误当缺省，长等待窗内过早打同一候选 |
| D3-9b | 云 anthropic base 约定 | **缺口 A** | `forwarder.py:375-379`（双约定：尾 `/v1`→拼 `/messages`，裸 base→拼 `/v1/messages`，Anthropic SDK 惯例兼容） | `server.py:1650,2717-2722`（无条件拼 `/messages`） | 用户照抄厂商文档贴裸 base 时 AF 拼出错误 URL（直路与池路径同病）；预设流程不受影响，手工录入路径与基线不一致 |
| D3-10 | 池动作表与常量 | 等价 | `model_pool/pool_forward.py:36-47,595-620` | `pools.py:267-270,417-588` | 常量逐值相等（60/1800/10/30s）、动作表同构（429 等待同目标、5xx 一次重试、401/403 冷却、4xx/501 终止不回退、404 隔离、committed 永不重放、预算 2×上限）；`2026-12-08-independent-model-pool/progress.md` R4 在案 |
| D3-11 | incompatible 信号（能力不匹配 400 切候选） | **缺口 A** | `model_pool/dispatch.py:60,627-634`（error.code→incompatible，切候选不冷却） | `pools.py:302,542-546`（信号已消费）；`server.py:1632-1774`（**传输回调从不置位**） | AF 设计（R4：「incompatible 信号……切候选不冷却」）已落 pools 消费端，但 `_pool_forward_once` 不解析 400 体 error.code → parallel_tool_use 类拒绝按 4xx 终止整池，基线语义是切下一候选 |
| D3-12 | 入口限流（RPM 令牌桶+并发门） | **缺口 B** | `ratelimit.py:1-110,188-347`（observe/reject 双模、server/model 二级）；`proxy/handler.py:1099-1104,4095-4097`（双入口 429 gate） | 无对应（全仓无 ratelimit/semaphore；grep 证实） | AF 网关不限流不限并发；基线 observe 模式至少记录不拒绝的观测面也无 |
| D3-13 | /v1/responses（Responses API） | **缺口 B** | `proxy/responses_bridge.py:1-60`（2026-11-17 用户裁决：原生优先、明确失败才 chat 兜底） | 无 `/v1/responses` 入口（server.py 仅 `/v1/messages`、`/v1/chat/completions`） | codex CLI 类客户端协议入口整域缺席 |
| D3-14 | 非流式响应缓存（R5） | **缺口 B** | `proxy/response_cache.py:171`；`proxy/handler.py:900-918`（stream=false+temperature=0 命中不记账防重复计数） | 无（grep 无 response_cache） | 缓存命中免推理与「命中不落账」语义均无 |
| D3-15 | CORS/OPTIONS 预检 | **缺口 B** | `forwarder.py:116-131,255-258`；`proxy/handler.py:665-673`（do_OPTIONS） | 无（grep Access-Control 空） | 浏览器跨域客户端直连网关场景无支持 |
| D3-16 | Anthropic 出口净化（tool_addition 剥离） | **缺口 B** | `proxy/anthropic_sanitize.py:123`；`forwarder.py:418-422`（#141：剥离 CC tool_addition、definition 并入顶层 tools，无块时逐字节恒等） | 无（grep sanitize/tool_addition 空） | AF anthropic 直通逐字节 verbatim（server.py:2717-2722），净化层未吸收；对拒绝附加工具块的云上游产生兼容差 |
| D3-17 | 出站凭据管理 | 等价 | `outbound_credentials.py:12-36`（单选择点恒等透传 stub）+ `egress.py:1-11`（显式无代理 opener） | `cloud.py:50-117,217-234`（secrets 域+env 回退+key_source）；`proxy.py` http.client 天然不走环境代理 | AF 为 IF stub 的超集（受管 secrets/外部 env/unset 三态、明文不出响应）；出站不走环境代理语义等值 |
| D3-18 | 计账：tokens 口径 | **缺口 A** | `proxy/usage.py:37-81`（prompt_tokens=总输入含缓存：input+cache_read+cache_creation；cached 单列） | `observability.py:251-282`（tokens_in=input_tokens 原值）、`observability.py:464-465`（流式同） | AF 对 Anthropic 协议少计 cache_read+cache_creation，且同一字段 tokens_in 对 OpenAI 协议=含缓存总量、对 Anthropic 协议=不含缓存——跨协议口径不一致且低于基线总量口径；cache_creation 全链丢弃 |
| D3-19 | 计账：SSE usage 合并 | **缺口 A** | `proxy/sse_buffer.py:146-158`（按字段 max-not-sum，零值不覆盖，PR#17 H1）；`anthropic_translate.py:255-260` | `observability.py:472-485`（last-wins 覆写，缺字段/0 打回） | 分片/重复 usage 块（IF 生产实证的 gateway 双 usage chunk 坑）在 AF 可把已计 tokens 打回小值/0 |
| D3-20 | 计账：TTFT 语义 | **缺口 A** | `proxy/sse_buffer.py:14-18`（v6.1：TTFT=首个内容 delta；header 时刻被明文判定「语义错误」） | `observability.py:290,321-324`（TTFT=上游首字节） | AF 恢复了 IF v6.1 之前的错误语义，聚合 TPOT 派生失真 |
| D3-21 | 计账：桥路径用量 | 等价 | `proxy/anthropic_bridge.py:89-114`（SseToAnthropic 收集 usage 但从不写 `handler._usage`→RequestLog 恒 0，IF 泄零缺陷） | `server.py:2916-3002,1753-1757`（scanner+桥机双采） | AF 补齐了 IF 桥路径用量泄零；直路/池路径均入账 |
| D3-22 | 引擎按需自启/自动切换 | 有意差异 | `proxy_manager.py:277-291,534-566`（auto-switch 开关、ensure_service、R0 冷却；`proxy/handler.py:1029-1036` 503+Retry-After:10） | `server.py:2624-2631`（switching→503+Retry-After:30，不自启） | AF 引擎生命周期显式化（A08 引擎所有权边界、block5a 生命周期硬化在案），不做请求路径自启/切换；切换窗 503+Retry-After 语义保留（数值 10s→30s） |
| D3-23 | 未知名显式拒绝不回落 | 等价 | `proxy/handler.py:1060-1063`（Step 6/7 fallback 已删除，「transparent-gateway 边界」） | `server.py:2694-2702`（404 no_route） | 双方同向：不静默回落第一个活跃模型 |
| D3-24 | 错误信封与脱敏 | 等价 | `anthropic_bridge.py:47-60`（Anthropic error 信封）；`test_secrets_isolation.py` | `translate.py:910-938`（map_upstream_error 类型映射）；`server.py:2937-2947,3030-3033`（出站前 `_scrub_secret_text`） | AF 信封化+已知凭据脱敏为超集；IF 桥裸回上游 body 片段 |

## 域4 能力包桥

| # | 语义点 | 判定 | IF 证据 | AF 证据 | 理由 |
|---|---|---|---|---|---|
| D4-1 | Catalog 形态与校验 | 等价 | `packs/catalog.py:22-94`（YAML；条目键白名单、risk_level 枚举 verified/experimental、pack_id 去重、manifest 严格校验） | `packs.py:26-39`（JSON；manifest 严格校验、fail-closed）+`packs_catalog.json:2-24` | 载体 JSON vs YAML 为形态差；AF 未复刻 risk_level 枚举/去重校验（当前单条目不触发），语义面（目录=审核清单、安装只收 pack_id）一致 |
| D4-2 | 真实包条目 | **缺口 B** | `packs_catalog.yaml@8c9f490:11-80`（4 条真实条目，能力覆盖 llm/embedding/tts/ocr，名称脱敏不入报告） | `packs_catalog.json`（仅 1 条 builtin 演示 stub） | 基线在用包在 AF 无可装条目；已有 5b 方案（真实 catalog + NInfer 包化，`2026-12-09-block5-local-delivery/progress.md:14,39`），B6-1 推后挂起——计入 B 队列时不新开设计，直接续 5b |
| D4-3 | Manifest schema | 有意差异 | `packs/schema.py:14-37,29-37`（artifacts+sha256/network(loopback)/execution 模板/sandbox/platforms/quantization/license、semver） | `packs.py:42-51,60-107`（AF 子集：launch_argv 直注、无 artifacts/network/execution/sandbox、版本任意非空串） | 「AF 子集、单轨桥（manifest→engines.json→引擎生命周期）」为在案设计（packs.py:1-2 桥重定义；block5 progress.md:14「单轨桥已定为统一入口」） |
| D4-4 | 准入：平台适用性 | **缺口 A** | `packs/admission.py:7-15,142-165`（平台维 compatible/incompatible/unknown、模板求交、缺事实=unknown 不放行） | `packs.py:230-244`（docstring 自称「平台+资源两维」，`admit(platform=…)` 形参**收下不用**） | AF 声明了平台维却未实现任何判定：跨平台包在 darwin/linux 均放行，与基线 platform_mismatch/platform_unverified 语义不一致（自身设计 docstring 也未兑现） |
| D4-5 | 准入：参数/资源门 | **缺口 A** | `packs/policy.py:9-13`（默认 4B/8192MiB）、`packs/admission.py:31-35,188-210`（参数门仅 llm/vl；peak_memory 对照 reserved；缺遥测 resource_unknown） | `packs.py:203-204,232-244`（默认 65536B、可调区间 [1024,65536]、参数门施于所有能力、无内存门） | IF 4B 默认在 AF 区间内不可达（下限 1024）；非对话能力（embedding 等）被 AF 参数门误伤；system_reserved_memory_mb 读而不用于判定 |
| D4-6 | 准入：隔离维（模板注册表+实测证据） | **缺口 B** | `packs/admission.py:39-137,168-185`（RuntimeTemplate/Evidence/审核档、降级双同意） | 无 | 无证据不放行、隔离级别判定整维缺席 |
| D4-7 | 沙箱维 | 有意差异 | `packs/sandbox.py:100`（SBPL） | `server.py:3189`（`sandbox_degraded: False  # E5：沙箱维裁（SBPL macOS 特有）`） | 在案明示裁剪（SBPL 为 macOS 特有机制），非遗漏 |
| D4-8 | 安装事务 | 有意差异 | `packs/installer.py:10-41`（staging→sha256 逐 artifact→健康检查→gateway_reload 九段状态机、失败清场不落半成品） | `server.py:1244-1286,3210-3264`（preflight→preparing_runtime→writing_config→installed；写 engines.json CAS） | 单轨桥重构：不搬运权重/工件（「权重不随包、原地引用」block5 progress.md:14）；下载/校验管道按 5b 设计随真实 catalog 一并回归 |
| D4-9 | 自定义包（URL+GGUF+试加载） | **缺口 B** | `packs/custom.py:1-13`（https→断点续传→sha256→GGUF 魔数→磁盘门→真引擎试加载→注册 custom.*） | 无 | 用户自备模型入包通道整域缺席 |
| D4-10 | 包升级/多版本回退窗 | **缺口 B** | `packs/installer.py:40-41,189-208`（upgrade、UPGRADE_KEEP_PREVIOUS=1、多版本目录共存） | `packs.py:193-198`（active_record 按 pack_id 挡 409，重装须先卸载；`upgrade.py` 是数据根整代备份，非包升级） | 同包新版升级路径与回退窗缺席 |
| D4-11 | 统一错误分类目录 | **缺口 B** | `packs/error_classify.py:1-19`（reason→kind/message/action 单一事实源，三面共用） | `server.py:3196-3207`（_packs_fail 逐点散写 reason/kind/message/action，形态同构但无目录） | 前后端共用映射目录未收编；AF 已具同构字段，收编成本低（B 类中偏小） |
| D4-12 | 卸载所有权与冲突 | 等价 | `packs/uninstaller.py:1-16`（只删自有 runtime/模型/受控 YAML；spec §7.2） | `server.py:1288-1386`（engine_spec 快照逐字相等才删；外部改动 409 保留现场；confirmed 门+affected_pools 披露比 IF 更保守） | 所有权边界语义一致（C2 终审），AF 增加显式确认与池影响披露 |
| D4-13 | 卸载窗数据面 503 | 等价 | `packs/uninstaller.py:9-10`（disabling_route 先行→新请求 503）+`proxy/handler.py:871-876`（pack_uninstalling） | `server.py:2617-2623`（stage=removing→503 pack_uninstalling） | 在途卸载拒绝接流语义一致 |
| D4-14 | 孤儿收敛/恢复语义 | 等价 | `packs/store.py:1-8`（状态-磁盘对账 reconcile，任意阶段杀进程可解释可修正） | `server.py:119-126`（启动 installing→failed）+`packs.py:132-190`（removing 孤儿收敛：停-if-owned→CAS→removed/failed，CAS 耗尽显式留痕） | AF 块5a 已补齐两类中断收敛且 CAS 可见性更强；机制不同（对账 vs 显式收敛）结果语义一致 |
| D4-15 | GPU 设备域（ownership.gpu_devices） | 有意差异 | `packs/store.py:23-26`（ownership 段含 gpu_devices）；IF 安装受理含设备域 | `server.py:1253-1255`（gpu_devices→400「本版本不支持设备域」） | 显式拒绝、fail-closed，非静默缺失；设备域回归时按原契约重开 |
| D4-16 | 状态文件 | 等价 | `packs/store.py:10-30`（state.json：status/stage/error/ownership） | `packs.py:110-129`（packs-state.json：status/stage/error/port/engine_spec；原子写+进程锁） | 字段子集、容错读（宽容降级）与原子落盘一致；所有权以 engine_spec 快照等值替代 IF ownership 段 |
| D4-17 | 运行时进程治理 | 有意差异 | `packs/supervisor.py:1-15`（独立进程组、drain 10s、rlimit）；`packs/managed_runtime.py:1-13`（resolve/verify/check_start，GPU idle-only） | `engines.py` 生命周期 + `server.py:1288-1300`（mgr.stop 尽力停） | 单轨桥把包进程治理并轨到 AF 引擎生命周期（block5a 硬化：互斥/休眠/外部所有者语义）；IF 的 rlimit/进程组收割未随桥吸收，随真实包化（5b）再评 |

## A 类缺口清单（0.1.17 闭合候选）

| ID | 一句话 | 关键落点 |
|---|---|---|
| A-1 | 云转发补显式 User-Agent 头（IF 实证封禁缓解） | `proxy.py`/`server.py` 云分支 |
| A-2 | 传输超时语义：池路径把 `remaining` 传导为 socket 超时 + committed 后 post-commit idle 解耦（IF #42/#41/终审 #7 同构），替换固定 610s | `proxy.py:51`、`server.py:1716` |
| A-3 | 直路云 429/5xx 重试+指数退避（IF 3 次 0.5/1/2s）；若无意收口须补裁决转有意差异 | `server.py:2821-2834` |
| A-4 | Retry-After 支持 HTTP-date 形 + 0..3600 钳制（IF 终审 #12 同构） | `server.py:1720-1727` |
| A-5 | 池 incompatible 信号接线：400 体 error.code（parallel_tool_use 类）→切候选不冷却（R4 已设计，传输层未置位） | `server.py:_pool_forward_once` |
| A-6 | 计账 tokens 口径对齐 `normalize_usage`：Anthropic 协议 tokens_in=总量（含 cache_read+cache_creation），全协议统一 | `observability.py:251-282,459-471` |
| A-7 | SSE usage 采集改按字段 max-not-sum、零值不覆盖（IF PR#17 H1 同构） | `observability.py:472-485` |
| A-8 | TTFT 改首个内容 delta 语义（IF v6.1 同构） | `observability.py` scanner + server 标记点 |
| A-9 | admit 平台维落地：platform 实参参与判定（manifest 无 platforms 视 unknown 或按模板推断，先给 fail-closed 最小实现） | `packs.py:230-244` |
| A-10 | admit 参数门分能力型（仅 llm/vl）+ 默认/区间对齐（4B 默认可达；system_reserved_memory_mb 实际参与内存门或明示裁剪） | `packs.py:203-244` |
| A-11 | 云 anthropic base 双约定兼容（尾 /v1→+/messages；裸 base→+/v1/messages，IF 同构） | `server.py:2717-2722,1650` |

## B 类外拆清单（0.1.18+ 队列，按依赖排序）

1. **真实 catalog + NInfer 包化**（= 已挂 5b，B6-1 推后；续用原设计不新开）——D4-2/D4-8 工件管道。
2. 入口限流域（RPM+并发门，observe/reject 双模）——D3-12。
3. /v1/responses 桥（原生优先+chat 兜底，用户裁决已冻结设计）——D3-13。
4. anthropic 出口净化层——D3-16。
5. 非流式响应缓存——D3-14。
6. CORS/OPTIONS——D3-15。
7. key 模型白名单（per-key models）——备忘行（归配置域审计，不计入本域 B 计数）。
8. 自定义包通道——D4-9。
9. 包升级/多版本回退窗——D4-10。
10. 错误分类统一目录——D4-11（小，可搭车）。
11. 准入隔离维（模板注册表+实测证据）——D4-6（依赖 1）。

**附注**：① D3-17 出站凭据、D3-22 自动切换为等价/有意差异，非缺口；② IF key 的 per-key 模型白名单（`proxy/auth.py:10-16,80-81`）对应 AF keys 域（enabled/expires_at 之外无 models 白名单），因 keys 域主审归配置域，此处挂 B-7 备忘不重复展开；③ 报告遵守 fixture 脱敏：未收录真实模型名/价格/provider 组合/凭据，IF catalog 条目以能力型描述。

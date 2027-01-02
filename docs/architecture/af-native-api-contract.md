# AF 原生域契约源（af-native-api-contract）

**定位（A02 收口，0.1.44/Q09）**：本文件是 AtlasFabric **AF 原生端点族的单一事实源**——
迁移自 IF 的槽位面（profiles/bindings/keys/engines/packs/security/cloud）与推理代理面
（`/v1/*`、`/pool/<name>/v1/*`）不在此列，各自契约见 `slot-11-routing.md`、
`slot-12-config.md`、`providers-contract.md` 与 IF 冻结快照 `api-spec/openapi.yaml`
（IF 侧不再扩写，AF 原生族只登载于此）。

**防漏登钉**：`packages/product/gateway/tests/test_af_native_contract.py` 从
`server.py` 的 `do_GET`/`do_POST` 分派提取 `path == "…"` / `path.startswith("…")`
路由字面，与本文档登载集**双向比对**——AF 原生族新增端点未登载即红，文档幽灵行
（源码已不存在的端点）同样红。本文档表格行格式即解析契约：
`| `路径` | 方法 | 门 | 语义 | 实现锚点 |`（方法列只允许 `GET`/`PUT`/`POST` 及其 `+` 组合）。

**门语义（全域统一）**：
- 管理写（POST/PUT/DELETE）：`_guard_local` 逐请求校验 Host/Origin 须回环
  （终审 C4：0.1.x admin 无鉴权，回环 + 本机控制台裁定；浏览器跨源 CSRF 为主要残面）；
- 管理读（GET）：依赖网关仅绑定回环；响应带 `Cache-Control: no-store` 者在表中标注；
- `/api/metrics*` 只读可见性不受凭据门影响（Q08 裁决：指标无身份标签）。

## /admin/pools（块4 模型池域，R2 唯一池写者 = 管理API）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/pools` | GET+PUT | 读=回环绑定；写=_guard_local | GET 池域管理读（全保真 + revision + 版本代，与三域 GET 同形）；PUT 池域 CAS 全量替换（唯一池写者 R2；同一校验器，错误形状与 validate 一致） | `_handle_put_pools`（server.py） |
| `/admin/pools/status` | GET | 回环绑定 | 全池双协议决策表（同一选择函数 R2，零副作用） | `_handle_pools_status` |
| `/admin/pools/catalog` | GET | 回环绑定 | 候选选择源：已配置可启停且显式开启 `pool_managed=true` 的 `task=llm` 本地引擎（`engines`/`local` 双键同值，停机态同样可选入编排；0.1.86）+ cloud 启用模型 + profiles 声明（结构面，无 base/凭据字段；S5 D4） | do_GET 内联（server.py） |
| `/admin/pools/validate` | POST | _guard_local | 只验不写（与 PUT 同一校验器、同一错误形状） | `_handle_validate_pools` |
| `/admin/pools/dry-run` | POST | _guard_local | 真实选择函数的零副差别名（R2）；响应 `decisions[]` 可携带可选 `hint`（0.1.69 Hint 首期，见下节登记） | `_handle_pools_dry_run` |
| `/admin/pools/servable-models` | POST | _guard_local | 管理面池可服务清单投影（与数据面发现同视图；0.1.29 F05） | `_handle_pools_servable_models` |
| `/admin/pools/real-test` | POST | _guard_local | 管理面实发测试——显式触发、1-token 强制、走池路径全链（0.1.30 MP08，#133 契约已批） | `_handle_pools_real_test` |

### /admin/pools/dry-run 的 `decisions[].hint`（0.1.69 Hint 首期登记）

方案与字段级 schema 的单一事实源 = [docs/sdd/architecture-hints/plan.md §2](../sdd/architecture-hints/plan.md)；
本节登记接口面增量。`hint` 为**可选**对象：仅 `POST /admin/pools/dry-run` 响应的
`decisions[]` 元素、且该元素 `reason=local_not_ready` 且 `included=false` 时由网关
投影（`pools_http._project_local_not_ready_hints`）；hint 只解释不改变选择——
候选纳入、鉴权、状态码、账本与既有字段（`candidate_id`/`included`/`reason`/
`responses_transport`）语义不变，无 hint 的行与旧响应同形。

- **规则与级别**：`rule_id` 首期固定 `routing.local_not_ready`；`severity` 封闭
  枚举 `info|warning|critical`，首条恒 `warning`（展示用途，不改变纳入判定）。
- **稳定对象**：`subject.kind=pool_candidate`；`subject.id` = 本行
  `candidate_id`；`subject.pool` = 响应池名（各 ≤128 字符，超限整条省略）。
- **证据**：`evidence.kind=routing_preview`、`source=pool_selector`；
  `reason_code` 与 `included` 取自本行；`previewed_at` 严格等于响应顶层
  `previewed_at`（≤40 字符）；`pool_revision` 严格等于顶层 `config_revision`
  （非负 int；源缺失即整字段省略）。
- **影响与动作白名单**：`impact` 固定文案 `候选未进入本次预览`；
  `next_step.action` 白名单= `open_local_inference`（唯一登记动作，控制台固定
  导航 `#/local`），`label` 固定文案 `查看本地推理`。未知动作由控制台按方案 §2
  降级（纯文本保留、跳转隐藏），网关不产生白名单外动作。
- **限额与降级**：单条 hint 紧凑 JSON UTF-8 ≤4096 字节（超限/字段缺失/类型
  错误/越界枚举/对象错绑 → 网关整条省略该 hint，原决策照常返回）。

## /admin/upgrade（U1；U3 T-08 扩任务面）

| 路径 | 方法 | 防护 | 契约 | 实现 |
|---|---|---|---|---|
| `/admin/upgrade/status` | GET | 回环守卫，no-store | 读取本机版本及已缓存的官方发布信息 | `upgrade_discovery.local_report` |
| `/admin/upgrade/check` | POST | 回环守卫，no-store | 刷新有界官方发布查询并返回同形响应。零安装和停机动作 | `upgrade_discovery.ReleaseCache` |
| `/admin/upgrade/jobs/<id>` | GET | 回环守卫，no-store | 单任务脱敏快照（白名单字段；16 位 hex ID 验形防穿越）；未知 404 | `upgrade_jobs_view.job_snapshot` |
| `/admin/instance/proof` | GET | 回环守卫，no-store | 实例身份证明：nonce 的 HMAC-SHA256 签名（密钥=锁 token）——CLI 发送凭据前的对端核验挑战（防端口复用冒充）；服务器只签不存 | do_GET 内联（server.py） |
| `/admin/upgrade/verify/<job_id>` | GET | 回环守卫，no-store | 真实验证授权账本状态读面（单次授权消费位+outcome；缺失 404） | `upgrade_verify.verify_status` |
| `/admin/upgrade/jobs` | GET+POST | 回环守卫，no-store | GET=任务快照清单（最新在前）；POST=计划+确认+幂等键在册申请（同键复用，计划冲突/失效 409，材料路径服务端派生），handoff 交接 worker | `upgrade_submit.submit_job` |
| `/admin/upgrade/verify` | POST | 回环守卫，no-store | 真实验证授权授予面（D3，0.1.53）：real 即消费位（O_EXCL 先落盘后请求，二次 409 verify_already_consumed 且结果未知时明示待复核）；synthetic 不占授权位 | `upgrade_verify.grant_verify` |
| `/admin/upgrade/verify/outcome` | POST | 回环守卫，no-store | 真实验证结果回写：一经写入不可覆盖（迟到结果不改写待复核判定）；无授权记录 409 | `upgrade_verify.record_outcome` |
| `/admin/upgrade/plan` | POST | 回环守卫，no-store | 计划绑定提交：body 仅 target_version，材料路径服务端从私有缓存派生（拒绝任意包/URL/命令/路径）；返回计划面（确认串=计划标识，D1） | `upgrade_submit.submit_plan` |

## /admin/diagnostics（Q07 自助诊断，0.1.42；P4 只读 RSI 诊断，0.1.74）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/diagnostics` | GET | 回环绑定；no-store | 只读自助诊断 7 域——零副作用纯读（文件读+内存投影，不 spawn 不写盘）；异常项带 next_step；诊断自身故障 500 如实浮出 | `diagnostics.build_diagnostics` |
| `/admin/diagnostics/rsi/<id>` | GET | _guard_local；no-store | P4 Linux AtlasInfer 实例级只读 9 字段 RSI 诊断（可选 `?generation=<int>&instance_id=<str>`）；仅回环 GET `:admin/v1/status`（拒重定向、≤2s、≤256 KiB），严格 9 字段白名单，零配置写、零路由健康账本写（L04/K12） | `rsi_diagnostics.collect_rsi_diagnostics` |

### /admin/diagnostics/rsi/<id> 的 9 字段白名单与实机映射（0.1.74 P4 登记）

- **输出白名单**（严格 9 键，禁止透传任何原始配置、凭据、路径或额外调试字段）：
  `deployment_id`, `runtime_generation`, `observed_at`, `collection_state`, `reason_code`, `engine_version`, `runtime_state`, `served_model`, `queue_depth`
- **AtlasInfer `0.2.26`（`atlasinfer:0.2.26-sm120a`）实机样本映射**：
  - `build_version` → `engine_version`
  - `state` → `runtime_state`
  - `model_id` → `served_model`
  - `queued_requests` → `queue_depth`
- **缺失/异常语义**：未核实或类型不符字段恒返回 `null`；重定向（`redirect_rejected`）、超限（`response_too_large`）、超时（`admin_timeout`）、失联（`admin_unreachable`）、结构失配（`schema_mismatch`）、过期代（`stale_generation`）、错实例（`instance_mismatch`）与非 AtlasInfer 实例（`not_atlasinfer`）分别显式标记，且**绝不写入路由健康账本**。

## /admin/oauth（块10 O4 S2，OAuth 账号域）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/oauth/accounts` | GET | 回环绑定；no-store | OAuth 账号掩码清单（R-O4-2：绝不含 token 明文） | `oauth.list_account_statuses` |
| `/admin/oauth/login/<provider>` | GET | 回环绑定 | OAuth Device 授权流状态查询（掩码设备码面） | `_handle_oauth_login_status` |
| `/admin/oauth/login` | POST | _guard_local | 发起 OAuth Device 授权流（掩码设备码面返回） | `_handle_oauth_login` |

## /admin/quota（块10 O4 S4，余量视图）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/quota` | GET | 回环绑定；no-store | 全 provider/账号余量视图（60s TTL 缓存；探针失败 = 该源无数据不误报 0） | `_quota_store.view` |
| `/admin/quota/refresh` | POST | _guard_local | 强制刷余量视图（绕过 60s TTL） | `_quota_store.view(force=True)` |

## /admin/config（配置域管理面；三域单域 PUT 见 slot-12-config.md）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/config` | PUT | _guard_local | profiles/bindings/keys 三域同代组合提交（CAS 序 profiles→bindings→keys，凭据发布域最后落笔；F2 半代回滚；跨域 binding→profile 校验锁内终审） | do_PUT 内联（server.py） |
| `/admin/config/version` | GET | 回环绑定；no-store | 轻量版本端点——实例标识 + 三域 revision + integrity 逐域诊断（ok/unknown/external_*/corrupted）；损坏域不炸端点（degraded 令牌） | `_generation_meta_locked` |
| `/admin/config/export` | GET | 回环绑定；no-store | 只读脱敏导出（Q09）：profiles 明文可携（无凭据值）/bindings 只出形状/keys+secrets 只出指纹；零明文门禁钉 test_config_snapshots | `config_diff.redacted_export` |
| `/admin/config/snapshots` | GET | 回环绑定；no-store | 最近有效配置快照清单（Q09：提交成功钩子滚动保留 5 份，mtime 降序） | `config_snapshots.list_snapshots` |
| `/admin/config/diff` | POST | _guard_local | 两份脱敏导出的差异预览（Q09）：body `{local, other}` → 差异行数组（纯函数面，服务端不落盘）；新增=local 独有、移除=other 独有 | `config_diff.diff_export` |
| `/admin/config/import/preview` | POST | _guard_local | S2 跨机配置导入差异预览（FR-25/AC-25）：body `{file_raw, selections?}` → 五组静态归属（added/identical/conflict/blocked/local_only）+行级影响+权威预览标识（15min 仅内存、重启失效）；服务端原始校验先行（重复对象键 object_pairs_hook 拒/413 按解析后 file_raw UTF-8 字节/409 仅 corrupted+external_unversioned，unknown=正常态）；零写入零上游请求；基线漂移返 200 新代 | `config_handlers.preview_parse/preview_compute` |
| `/admin/config/import/apply` | POST | _guard_local | S3 导入应用（FR-26）：body `{preview_id, request_id}`——锁内第一步幂等回执（M1）/消费标记仅 CAS 后置位/维护+快照覆盖+空 root 门禁 503/CAS 只写 profiles/写后 bindings-keys 核对 drift→written_unverified；AC-26a 幂等语义 | `config_handlers.apply_request` |
| `/admin/config/import/status` | GET | _guard_local | S3 导入任务状态：断线三分支只比 profiles 域（M5②）；不暴露原文件内容；无记录 200 unknown；no-store | `config_handlers.status_request` |
| `/admin/config/import/restore` | POST | _guard_local | S3 导入恢复（独立语义，不复用整代 restore）：restored 幂等第一分支/bindings-keys 先比 409 零写/只对 profiles 以新 revision 提交旧内容（AC-26a 7→8→9） | `config_handlers.restore_request` |
| `/admin/config/restore` | POST | _guard_local | 最近有效配置恢复（Q09）：CAS 预检（current revisions vs expected）→ 快照三域覆盖 + 重建 `.integrity.json` 基线；冲突 409 如实回执；快照无 secrets（零明文不涉及） | `config_snapshots.restore_snapshot` |

## /api/metrics（Q08 指标可信度 + provider 归属）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/api/metrics/daily` | GET | 回环绑定；no-store | 逐日趋势序列（Q08 #1 收口）：本地自然日桶连续 days 天（空日补 0）；days 1..30 非法回退 7；无身份标签 | `requestlog.daily_series` |
| `/api/metrics/providers` | GET | 回环绑定；no-store | provider 归属聚合（v6 记账列）：窗口 24h\|7d\|30d 非法回退 24h + cloud.json `budget_warning` 越线标注（仅标注不熔断）；口径 = 窗口 tokens_in+tokens_out（无价格数据，fixture 脱敏红线） | do_GET 内联（server.py） |
| `/api/metrics/costs` | GET | 回环绑定；no-store | 窗口成本聚合（C3/T-20，读时派生直和）：窗口 {24h,7d,30d} **独立枚举未知值 400**（显式预算语义不静默回退——与 providers 面不同则）；as_of 显式可选（缺省 now，分页/汇总共用同一截止时点）；by_currency[] 四态 reached/incomplete/unset/ok + 分原因计数（**两级口径**：组级=币种平行视图；顶层=尝试级唯一分类禁叠加——C3-F/X2）；legacy_unattributed_requests（旧行不归属不推算）+ coverage_incomplete（**日志覆盖语义**：legacy 或计量写失败——C3-G）+ metering_failures_total；受限态=providers 面先例（窗口级总量骨架 + restricted_sections:["by_currency"]，组身份/金额/status/threshold 整组进 detail 门）；聚合不携带账号/密钥/原始请求/错误文本；提示不参与选路 | `pricing.aggregate_costs` / do_GET 内联（server.py） |

## /admin/prices（C2/T-19 价目域，0.1.58；D5 裁决：本机版本化价目+预算仅提示）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/prices` | GET+PUT | PUT=_guard_local | GET 价目全量读（revision + 区间列表，no-store）；PUT CAS 全量替换——校验 fail-closed：同键（provider/model/币种）区间左闭右开，显式闭合区间穿插重叠拒绝（to=from 相邻允许），开放末端（to=null）允许更晚起点接续（估值按 from 最晚命中），已写入区间（键+起点）值不可变（修正=新增更正区间，整键删除=历史估值退化缺价），价列限字符串形 Decimal 有限非负，币种 ISO 大写三字母，时间戳 UTC 规范形；400 invalid_config（issue 用户可读）/ 409 revision_conflict。金额不落库，读时派生（`/api/requests/<id>` 明细态附 `cost.attempts`） | `config.write_prices` / `_handle_put_prices`（config_handlers.py） |

## /admin/costs（C3/T-20 预算域，0.1.59；D5 裁决：金额阈值仅提示，禁按金额改写选路）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/costs/budgets` | GET+PUT | PUT=_guard_local | GET 阈值配置全量读（revision + display_enabled + thresholds，no-store；threshold 唯一管理读门——聚合面受限态不带）；PUT CAS 全量替换（**可变现行配置**，评审 C3-C：不复用价目区间不可变机器，阈值变更即时生效下次聚合）——校验 fail-closed：threshold 字符串形 Decimal 有限非负（threshold=0 允许=恒 reached）、窗口白名单 {24h,7d,30d}、币种 ISO 大写三字母、(provider,currency,window) 重复拒；400 invalid_config / 409 revision_conflict（返回当前代） | `config.write_budgets` / `_handle_put_budgets`（config_handlers.py） |

## /admin/network（Phase 6 N4/T-30 企业代理管理与诊断域，0.1.78）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/network` | GET+PUT | _guard_local；no-store | GET 脱敏网络与代理状态读面（区分已保存配置与运行实例快照、覆盖来源、凭据已设状态与不可反查标识、`restart_required`、可用 CA 清单；绝不回显凭据明文）；PUT 锁内 CAS（`expected_revision`）原子写并切代，支持显式 `credential_action`（`keep`/`replace`/`clear`，拒绝脱敏占位符回写），失败保留旧代并回收暂存凭据（409 返回当前代、400 字段错误） | `network_handlers.handle_get_network` / `handle_put_network` |
| `/admin/network/preview` | POST | _guard_local；no-store | 零网络、零状态写出口决策预览：仅接受本机已登记 `provider_id` 与可选受限候选配置，服务端核准目标并返回将用出口、来源、绕行/阻断原因与配置代（拒绝自由 URL） | `network_handlers.handle_preview_network` |
| `/admin/network/test` | POST | _guard_local；no-store | 受控连接阶段测试：仅接受已保存 `provider_id`、`expected_revision`（过期 409）与显式确认，限时限频仅测连接阶段（直连 DNS/TCP/TLS 或代理可达+适用 CONNECT/目标 TLS，零模型生成、HTTP 正向仅连代理不报告模型可用），返回脱敏阶段枚举与耗时 | `network_handlers.handle_test_network` |

## /admin/engines/presets（AtlasInfer 分模型全长上下文典配与自定义模式，0.1.79）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/engines/presets` | GET | 回环绑定；no-store | 列出内置分模型全长上下文典配目录及用户自定义模式（支持 `?adapter=atlasinfer&model=<model_id>`），返回 `schema_version`、`ram_sizing_policy`、各模型独立 `models.<id>.scenarios`、`presets[]` 与 `custom_presets[]` | `engine_presets.list_presets`（`engine_handlers.py`） |
| `/admin/engines/presets/<preset_id>` | GET | 回环绑定；no-store | 返回单个内置或自定义典配详情与所属模型独立场景/能力声明（支持 `<model_id>` 解析默认典配）；未知返回 404 `unknown_preset_id` | `engine_presets.get_preset_detail`（`engine_handlers.py`） |
| `/admin/engines/presets/custom` | GET+POST | GET=回环绑定 no-store；POST=_guard_local no-store | 列出或保存用户自定义模式预设（`custom:<model_id>/<name>`，`<root>/presets/custom/` `0600` `O_NOFOLLOW` 原子写），强检白名单/禁止键/模型能力矩阵/零 Swap 规划 | `engine_presets.list_custom_presets` / `save_custom_preset`（`engine_handlers.py`） |
| `/admin/engines/presets/plan` | POST | _guard_local；no-store | 零副作用只读规划：按宿主机 `device.host_facts()` + RAM 探测或显式参数计算三层内存（VRAM/流式 RAM/热 RAM/SSD）零 Swap 配比、最终 `tuning`、预览 INI、`preset_fingerprint`、`warnings` 与 `blocking_errors` | `engine_presets.plan_preset`（`engine_handlers.py`） |
| `/admin/engines/presets/import` | POST | _guard_local；no-store | 典配导入与引擎注册：校验模型非软链/可选 SHA-256、`/cache` 非嵌套、能力互斥、零 Swap 规划与 K11 别名冲突；`dry_run=true` 零写盘预览，`dry_run=false` 原子写 `0600` `O_NOFOLLOW` `<root>/presets/engines/<engine_id>.conf` 并 CAS 更新 `engines.json` | `engine_presets.import_preset`（`engine_handlers.py`） |
| `/admin/engines/presets/switch` | POST | _guard_local；no-store | 已登记 AtlasInfer 受管引擎场景化一键切换与启动：校验目标典配归属本引擎模型、CAS `expected_revision` 与零 Swap 规划，原子更新 `<root>/presets/engines/<engine_id>.conf`（`0600`）与 `engines.json`；`start=true` 时同引擎在跑执行 `mgr.restart`，否则执行 `mgr.switch` 自动停净竞争独占 GPU 引擎并拉起目标场景 | `engine_presets.switch_engine_preset`（`engine_handlers.py`） |

> 配套删除端点（`DELETE` 方法不入上表三方法比对器，与 `DELETE /admin/oauth/<provider>` 同则）：`DELETE /admin/engines/presets/custom/<id>`（`_guard_local`；no-store；`engine_presets.delete_custom_preset`）——删除指定用户自定义模式预设，若正被任何受管引擎 `preset_meta.active_preset_id` 引用则返回 `409 preset_in_use`。

## /admin/engines/scenes（AtlasInfer 场景一键启停、原子切换与异步账本，0.1.79）

| 路径 | 方法 | 门 | 语义 | 实现锚点 |
|---|---|---|---|---|
| `/admin/engines/scenes/status` | GET | 回环绑定；no-store | 返回宿主硬件态势、每张 GPU 活跃场景、所有已注册 AtlasInfer 引擎的可切换模式（内置 + 自定义）、基于容器标签 `af.preset_id`/`af.preset_fingerprint` 的零猜测漂移检测（`drift`）与在途/最近任务 | `scene_ops.SceneManager.scenes_status`（`engine_handlers.py`） |
| `/admin/engines/scenes/start` | POST | _guard_local；no-store | 一键启动场景（`{scene_id\|preset_id, engine_id?, request_id?, wait?, timeout_s?}`，同步支持查询串 `?wait=true&timeout_s=<N>`）；同模式已运行返 `200 already_running`，同 GPU 已被他引擎占用返 `409 gpu_occupied_by_engine`；正常受理写入 `<root>/scene-jobs/` 并返 `202`（或 `wait=true` 返终态） | `scene_ops.SceneManager.start_scene`（`engine_handlers.py`） |
| `/admin/engines/scenes/stop` | POST | _guard_local；no-store | 一键优雅停止场景（`{engine_id? \| active?: true, gpu_uuid?, request_id?, wait?, timeout_s?}`）；经 P1 `managed_reclaim` 核实退场与租约释放（未证实返 `409 pending_reclaim`），严格保留 64 GiB `/cache` 与 `0600 tuning.conf` | `scene_ops.SceneManager.stop_scene`（`engine_handlers.py`） |
| `/admin/engines/scenes/switch` | POST | _guard_local；no-store | 一键原子切换场景（`{target_scene_id\|target_preset_id, target_engine_id?, auto_rollback?: true, expected_revision?, request_id?, wait?, timeout_s?}`）；统一编排同模型切模式、跨模型独占热切换与冷启动，含同 GPU 单飞互斥（`409 scene_transition_in_progress`）、15 分钟 `request_id` 幂等（`409 idempotency_conflict`）与失败自动回滚（`rolling_back`→`rolled_back`/`rollback_failed`） | `scene_ops.SceneManager.switch_scene`（`engine_handlers.py`） |
| `/admin/engines/scenes/jobs/<job_id>` | GET | 回环绑定；no-store | 查询单次启停/切换任务实时阶段与耗时明细（支持网关重启后离线读 `<root>/scene-jobs/job-<16hex>.json`）；非法或未知 `job_id` 返回 404 `unknown_scene_job` | `scene_ops.SceneManager.scene_job_snapshot`（`engine_handlers.py`） |

## 变更规程

1. 新增/修改 AF 原生族端点 → **先改本文档对应族表**（含方法、门、一句语义、实现锚点）；
2. 同 PR 内 `test_af_native_contract.py` 必须绿（提取集 ⇄ 登载集双向一致）；
3. 语义破坏性变更须在表行尾追加版本注记（如「0.1.44 起 CAS 恢复 409」），
   不改写历史行语义。

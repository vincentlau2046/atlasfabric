# P0-3 符号对照表（G3 定稿——T5）

> 基线：main 028751c；本表随 T3/T4 实际搬移定稿（survey 预测与实搬差异以本表为准）。
> 行号一律不锚（符号检索定位——契约引用约定同款）。文件行数（T4 后）：
> `server.py` 3859 ｜ `cloud_handlers.py` 878 ｜ `pools_http.py` 1663（T5 收口实数；行号不锚，仅备注）。

## 1. 模块→符号对照

### server.py（留守：入口/分发/plumbing/数据面核心/校验族/Responses 部分回流）
| 类别 | 符号 |
|---|---|
| 入口三件 | `GatewayServer`、`Handler(CloudHandlersMixin, PoolsHandlersMixin, BaseHTTPRequestHandler)`（make_server 内嵌）、`make_server` |
| 分发主链 | `do_GET/do_PUT/do_POST/do_DELETE`、`_serve_console`、`_guard_local` |
| plumbing | `_json/_err_json/_pool_error_json/_read_body/_record/_emit/_guard_api_key/_telemetry_detail_allowed` |
| 数据面核心 | **`_handle_inference`**（留守=churn 最小；cloud 重试/退避/429 联动全逻辑原状） |
| 桥/翻译 | `_bridge_sse_pump/_bridge_json_response`、`_scrub_secret_text` |
| 校验族 | `_validate_profiles/_validate_bindings/_validate_engines/_validate_keys/_extract_profile_key_channel` |
| 注入面 | `ServerDeps`、`CloudRuntimeState`（类）；`Handler.deps/Handler.cloud_rt` 类属性挂载 |
| 共享状态 | `_ADMIN_WRITE_LOCK`（模块级，经 deps 引用）、`_POOL_COOLDOWNS`（单源 pools_http，deps 引用） |

### cloud_handlers.py（线 A 域——写者 Mac）
| 类别 | 符号 |
|---|---|
| mixin 方法 | `_cloud_body/_cloud_mutate/_cloud_view/_cloud_key/_cloud_oauth_pick/_cloud_credential/_set_auth_header(@staticmethod)/_handle_oauth_login/_handle_oauth_login_status/_handle_oauth_delete/_cloud_parse(@staticmethod)/_handle_cloud_add/_handle_cloud_delete/_handle_cloud_discover/_handle_cloud_test/_handle_cloud_provider_test/_handle_cloud_provider_models/_handle_cloud_provider_update/_handle_cloud_provider_alias/_resolve_direct_target` |
| 模块级 | `_cloud_probe_model/_split_source_address/_cloud_provider_model/_anthropic_messages_path/_openai_chat_path/_CloudHttpError`、常量 `CLOUD_USER_AGENT/CLOUD_DIRECT_RETRIES/CLOUD_BACKOFF_BASE_S/CLOUD_BACKOFF_MAX_S/CLOUD_RETRY_WINDOW_S/ANTHROPIC_MESSAGES` |

### pools_http.py（线 B 域——写者 vince-pc）
| 类别 | 符号 |
|---|---|
| mixin 方法 | `_handle_put_pools/_handle_validate_pools/_engine_runtime_states/_engine_ready/_merged_model_view/_handle_pool_models/_pool_servable_view/_handle_pools_servable_models/_handle_pools_real_test/_handle_v1_models/_handle_pools_dry_run/_handle_pools_status/_passthrough_pump/_pool_forward_once/_handle_pool_inference` |
| 模块级 | `_pool_no_eligible_message/_affected_pools_for_models`、常量 `_POOL_ERROR_STATUS/_POOL_RETRY_AFTER_S/_POOL_ANTHROPIC_ERROR_TYPES/_POOL_UPSTREAM_STATUS_TYPES`、`_POOL_COOLDOWNS`（盒）、`CHAT_COMPLETIONS/_ROUTE_READY_BUDGET_S/_profile_ingress_allows`（单源化+server 回流） |
| Responses 族（单源化偏离，Ruling 见 ledger） | `responses_state_reject/_responses_error_envelope/_responses_count/_responses_positive_int/_responses_image_part/_responses_message_to_chat/responses_to_chat/chat_usage_to_responses/_responses_status_of/_new_responses_id/chat_to_responses/ChatSseToResponses/ResponsesSseChain` |

## 2. #152 触点→文件表（Mac 终审①交接面）
| #152 触点 | 拆分后落点 | 线 A 后续修复写哪 |
|---|---|---|
| discover 列模型 URL 归一 | `cloud_handlers.py`（_handle_cloud_discover） | 线 A 域内直写 |
| D2a/D2b 直路云分支转发 URL 归一 | 留守 `server.py`（_handle_inference 内） | 共享协调面（rebase-only） |
| `_openai_chat_path` | `cloud_handlers.py`（随 T3 搬移；与 `_anthropic_messages_path` 同治） | 线 A 域内直写（server 经回流 import 消费） |

## 3. P0-1 契约锚点同步（Mac 终审④轻量签认面——仅锚点零语义）
| 契约处 | 旧锚 | 新锚 |
|---|---|---|
| §3 寻址行/§4 直路由行 `_resolve_direct_target` | @ server.py | **@ cloud_handlers.py** |
| §1 discovery_enabled 行/§4 发现行 `_handle_cloud_discover` | @ server.py | **@ cloud_handlers.py** |
| §4 发布行 `_merged_model_view` | @ server.py | **@ pools_http.py** |
| §4 入池行 `build_runtime_view` | @ pools.py | 不变 |
| §2 发现面现状段 `_cloud_candidates` 写点 | server.py:4133 | **cloud_handlers.py（_handle_cloud_discover 内）**；缓存容器=ServerDeps/CloudRuntimeState（server.py make_server） |
| §3 URL 行 `_anthropic_messages_path`/`_openai_chat_path` | server.py | **@ cloud_handlers.py** |

## 4. 共享文件写者指派（G3 行要求）
| 文件 | 写者 |
|---|---|
| `cloud_handlers.py` | 线 A（Mac）主写 |
| `pools_http.py` | 线 B（vince-pc）主写 |
| `server.py` / `scripts/acceptance/p03-split-parity.sh` / 契约测试文件 | 共享协调面（先合方写、后合方 rebase-only；file-touch 预告先行） |
| 门禁域清单（T6） | cloud_handlers.py→cloud 域；pools_http.py→routing 域（§7+脚本同 PR） |

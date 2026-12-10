# SDD ledger — plan: 块8 O2 协议全桥（0.1.19；#92 §2.2，用户 2026-12-10 托管）

设计状态：**定稿 v1（2026-12-10）**｜版本 0.1.19。

## 工作分解（TDD）

- [x] S1 **反向桥 OpenAI Chat → Anthropic /v1/messages**（anthropic_reverse.py
  新增分区模块，见实施记录 @899a040）：
  请求向（system/developer 合并顶层 system；user/assistant/tool 转换+相邻同角色
  合并满足交替约束；tool→input_schema；tool_choice/reasoning_effort→thinking；
  缺省 max_tokens 兜底）；响应与 SSE 双向（thinking/text/tool_use/stop_reason→
  choices[0].message+chat.completion.chunk；usage 三桶恒等）；原生直通短路（入站
  协议=上游原生协议时字节直通，仅别名/池 model 改写最小替换——与既有直路重合，
  复用 bridge=False 既有分支）
- [ ] S2 **无状态 POST /v1/responses**：instructions+input items（message/
  function_call/function_call_output/input_image）与扁平 function tools 双向映射
  至内部调用；response.created→output_item.*→completed 标准 SSE；统一
  SseUsageScanner 记账；含非空 previous_response_id 且目标未声明
  responses_native:true → 400 unsupported_stateful_response（fail-closed，网关
  绝不建会话状态库）
- [ ] S3 **官方 SDK 契约门禁**（dev deps：openai+anthropic 官方 Python SDK，不进
  npm 产物）：tests/test_official_sdk_compat.py——官方客户端直打本地网关，跨协议
  流式/工具调用/Thinking 回归
- [ ] S4 **只读 atlasfabric connect <claude-code|codex|openai>**：输出接入片段
  （一键复制面后续 O5）；绝不写 ~/.atlasfabric 之外任何宿主文件
- [ ] S5 **0.1.19 发版**：三镜像+双 CHANGELOG+e2e+发布链

## Rulings

- R-O2-1（S1 复用面）：正向桥既有 translate.py 语义不动；反向桥为**新增**转换层
  （anthropic_reverse 模块或同文件分区），两者共用 usage/工具映射测试基建。
- R-O2-2（/v1/responses 目标）：原生支持上游（Codex OAuth——O4 才有）首期仅
  Chat/Messages 目标；responses_native 声明字段预留，0.1.19 无原生目标=一律映射。
- R-O2-3（SDK 门禁隔离）：dev deps 安装于 CI/本地 venv，**不进 build-product 产物**
  （D1 红线）；契约测试标记 skip-if-no-sdk（无网环境不炸 CI——CI 装了就跑）。
- R-O2-4（S1 实施偏差，待评审裁决）：pools.py `build_candidates_view` cloud 候选
  可服务性一行——`openai_ok = openai_base or anthropic_base`。该派生注释面本义
  「协议可服务性（配置面派生，**含桥**）」，anthropic_ok 既有正向桥 or-语义
  （anthropic_base 或经 openai 端点桥接），本行补反向对称（openai 入站经
  anthropic_base 反桥转发）；不改则池面 anthropic-only provider 候选对 CHAT
  入站恒 `no_evidence`，S1 接线在池面成死路。profile 候选不受影响（
  openai_base_url 为 binding 必填——反向桥不入 profile 面）。

## 评审记录

（待 Mac 评审）

## 实施记录（S1，vince-pc 2026-12-10）

- S1 ✅ @899a040：
  - **模块**：`anthropic_reverse.py` 新增分区模块（translate.py 字节零改动——
    仅复用其公开纯函数 canonical_json_string/clean_schema/map_upstream_error；
    R-O2-1 落实）。
  - **请求向** `chat_to_anthropic`：首段 system/developer 合并顶层 `system`
    （中段降级 user——正向桥同则）；user/assistant/tool 转换 + 相邻同角色合并
    （合并 user 内 tool_result 块前置——Anthropic「tool_result 居首」约束）；
    tools→input_schema（clean_schema 复用，非 function 工具不转发）；
    tool_choice 映射（auto/none/required→any/function 选择器；
    parallel_tool_calls=false→disable_parallel_tool_use）；
    reasoning_effort→thinking.budget_tokens 阶梯（minimal 1024/low 4096/
    medium 8192/high 16384/xhigh·max 32768；与强制 tool_choice（any/tool）
    冲突时保工具丢 thinking，temperature/top_p 随 thinking 在场一并省略；
    max_tokens≤budget 上抬 +1024）；max_tokens 缺省 4096 兜底
    （max_completion_tokens 优先）；stop→stop_sequences（≤4）；stream 直传。
  - **响应向** `anthropic_to_chat`：thinking/text/tool_use/stop_reason→
    choices[0].message（reasoning_content 承载 thinking）；stop_reason→
    finish_reason（end_turn/stop_sequence/pause_turn→stop、max_tokens→length、
    tool_use→tool_calls、refusal→content_filter、未知→stop）+ has_tool_use
    兜底；usage 三桶恒等（prompt=input+cache_read+cache_creation，cached 单列
    cache_read——A-B6 与正向桥口径互逆）。
  - **SSE 向** `AnthropicSseToChat`：message_start/content_block_*/message_delta/
    message_stop → chat.completion.chunk 标准流（role 首 chunk、finish 终块、
    usage 终块、[DONE] 哨兵；usage 按字段 max 合并——A-B7 同则）；流内 error
    事件→纯 data 行 {"error":…}，EOF 无 message_stop→错误帧，均不伪装成功
    （对齐正向桥 0.1.14 语义）。
  - **接线**（server.py）：直路由引擎分支（`anthropic_native` × CHAT 入站 →
    /v1/messages）、云分支（仅 anthropic_base provider × CHAT 入站 → A-B11
    双约定路径规则）、池路径 local+cloud 候选同判定；`bridge` 三态
    False|True|"reverse"；`_bridge_sse_pump` 扩 name=None 纯 data 行帧（正向桥
    事件名帧行为不变）；`_bridge_json_response` 增 direction 参数（缺省
    "anthropic"=既有行为）；错误信封按客户端协议分形（OpenAI error 外壳复用
    正向桥消息解析）；usage 记账恒吃上游原始字节（scanner A-B6 口径零改动）。
  - **原生直通短路**：与既有直路重合，复用既有 bridge=False 分支（CHAT×
    openai_base、messages×anthropic_base/anthropic_base_url、引擎 native
    messages 直通——仅别名/池 model 改写最小替换语义不变，回归钉
    test_bridge_chat_completions_untouched/test_native_upstream_passthrough/
    test_nonstream_openai/test_cloud_dual_base_chat_passthrough_unchanged 全过）。
  - **测试**（TDD RED→GREEN）：tests/test_anthropic_reverse.py 36 单元 +
    tests/test_reverse_bridge_http.py 11 接线（_stub_engine.py 增 anthropic
    模式，tests 域内；fixture 全脱敏）。全量 pytest **1017 passed + 10
    subtests**（基线 970+10 净增 47，正向桥/传输/记账既有测试零改动全绿）；
    e2e 候选包（本分支构建，sha256
    23797837788ab93c442470eab5beadbe659b3faeab0466453c2405e5a9083bc5）
    product-e2e.sh **PASS**（48 PASS / 0 FAIL，含步 30/31/32 既有断言）。

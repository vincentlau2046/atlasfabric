# SDD ledger — plan: 块8 O2 协议全桥（0.1.19；#92 §2.2，用户 2026-12-10 托管）

设计状态：**定稿 v1（2026-12-10）**｜版本 0.1.19。

## 工作分解（TDD）

- [ ] S1 **反向桥 OpenAI Chat → Anthropic /v1/messages**（translate.py 扩展）：
  请求向（system/developer 合并顶层 system；user/assistant/tool 转换+相邻同角色
  合并满足交替约束；tool→input_schema；tool_choice/reasoning_effort→thinking；
  缺省 max_tokens 兜底）；响应与 SSE 双向（thinking/text/tool_use/stop_reason→
  choices[0].message+chat.completion.chunk；usage 三桶恒等）；原生直通短路（入站
  协议=上游原生协议时字节直通，仅别名/池 model 改写最小替换）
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

## 评审记录

（待 Mac 评审）

# Phase 6 · 企业代理技术设计

[决策](plan.md) · [任务](tasks.md) · [验收](acceptance.md) · [逐版交付](release-plan.md)

基线目录为 `packages/product/gateway/atlasfabric_gateway/`。先用 `rg 'build_upstream_client|http_client|urlopen|trust_env' -g '*.py' -g '!**/_vendor/**'` 复核最终调用面。

## N1

### 根因与切入点

`server.make_server` 建立进程级客户端，直路和 `pools_http.py` 都向 `proxy.forward` 传递它。另有 `_default_client()` 惰性入口。当前 `build_upstream_client()` 同时设置自定义 transport 和 `trust_env=False`。仓内 `_vendor/httpx/_client.py` 的条件是 `trust_env and transport is None`。仅切换布尔值仍不会加载代理。保留自定义传输及显式环境隔离。禁止手改 vendor 或全局修改 os.environ。

### 本地配置 v1

新增 `<root>/network.json`，由 network_config.py 单写。示例为合成配置，省略字段取下述默认值。

```json
{
  "schema_version": 1,
  "revision": 7,
  "proxy": {
    "mode": "manual",
    "http": "http://proxy.example.test:8080",
    "https": "http://proxy.example.test:8080",
    "no_proxy": ["localhost", ".internal.example.test", "10.20.0.0/16"],
    "credential_ref": "proxies/corporate",
    "ca_bundle": "corporate.pem"
  },
  "providers": {
    "fixture-a": {"proxy_mode": "direct"},
    "fixture-b": {"proxy_mode": "inherit"}
  }
}
```

- 缺文件视为 revision 0、direct、空覆盖。文件存在但损坏、未知字段或版本越界时保留本机管理与修复能力，阻止受影响外部请求。管理提交校验失败保留最后有效代并显式报告冲突或无效状态。启动无有效代时禁止静默直连。
- 存储模式只允许 direct、environment、manual。供应商覆盖还允许 inherit，以稳定供应商 ID 为键，缺省 inherit。显式 manual 使用同一组手动参数。供应商删除后旧覆盖标为失效，重新绑定需确认。若 ID 可复用，删除时清理或绑定身份代。
- `http`、`https` 按目标协议选择。首版代理 URI 仅允许 http://host:port，端口 1–65535，拒绝用户信息、查询串、片段和非根路径。HTTPS 目标通过 CONNECT。Basic 凭据复用本机秘密存储，引用命名空间需独立校验。Basic 在明文代理链路上可被读取，仅在经批准的可信代理链路开启。
- `ca_bundle` 为本机受控证书目录内标识，拒绝路径穿越、链接逃逸和非证书内容。原有信任根上追加企业 CA，保留证书链和主机名校验。CA 与凭据按显式配置的代理端点绑定，环境代理地址不同或变化时禁止复用其他端点的认证信息。环境模式首版只接收无用户信息 URI，需认证时使用 manual。
- N1 只实现解析、校验和纯决策。N2 才接全局出口，N3 开放供应商覆盖，N4 开放管理写入。提前写入未支持的非默认策略须明确报未支持，禁止伪装为生效。

### 唯一决策顺序

拟新增 egress_policy.py，输入为不可变配置代、启动环境快照、用途、供应商 ID、规范化目标。输出 `route=direct|proxy|blocked`、`source`、`reason`、`revision` 和内部连接池键。缺少上下文的外部请求执行全局策略。网络层禁止复用来自用户请求头的代理参数。

1. 验证协议和目标，沿用原有目标安全限制。网关自身回环、托盘、管理请求和已登记本机引擎强制直连。区分 127.0.0.0/8、::1、IPv4 映射回环和规范 localhost，禁止用字符串前缀匹配。私网地址按规则处理。
2. 全局模式取拟新增启动参数 `--proxy-mode` → `ATLASFABRIC_PROXY_MODE` → 文件 → direct。启动参数只覆盖全局默认。供应商显式策略高于全局默认。direct 立即返回，不解析无关环境变量。
3. environment 从网关进程启动快照取对应协议变量，缺失才用 ALL_PROXY。大小写同值合并，值冲突报错。Windows 以实际可见环境为准。禁止自动读取系统代理注册表、PAC 和桌面系统设置。manual 只用文件端点和列表。
4. 对当前模式解析 NO_PROXY 或 no_proxy。环境列表以逗号分隔，去空白和空项。规范化主机大小写、尾点、IDNA、IPv6 方括号和默认端口。裸域名精确匹配，前导点匹配根域及点边界子域，host:port 限定端口，CIDR 只匹配字面 IP。拒绝畸形条目。单独的 * 表示全部绕行，保存时列出影响并要求确认，环境来源在诊断中突出显示。匹配过程不做 DNS 查询。
5. 命中绕行返回 direct，否则需要有效代理。缺端点、无效引用、证书错误返回 blocked 和稳定原因。代理连接失败时保持原决策，不重算成直连。每次请求固定配置代，每个池候选按自己的目标重算出口。

## N2

### 传输生命周期

- 将 `_UpstreamTransport` 的池构造提取为工厂。直连使用 httpcore.ConnectionPool，代理使用仓内 httpcore.HTTPProxy。两者保留 `_WatchBackend`、retries=0、禁止重定向、Accept-Encoding identity、四段预算及既有流关闭语义。HTTP 目标使用正向请求，HTTPS 通过 CONNECT 后对目标主机执行 TLS。
- server 持有客户端注册表。池键至少区分直连/代理、端点、凭据代、CA 代和配置代。禁止用明文秘密作键或标签。并发首次创建加锁。保持现有进程总并发上限，排队计入剩余预算，限制空闲池数量，禁止每个供应商复制整份连接上限。
- `proxy.forward` 在发请求前取得租约。租约随 UpstreamResponse 到流结束、下游取消或异常才释放，close 幂等。新配置先校验、构造再发布，旧代只排空，server_close 清理全部代。默认客户端入口必须显式受同一策略约束或限定在隔离测试。
- 剥离客户端送来的 Proxy-Authorization、Proxy-Connection 及 Connection 指定的逐跳头。代理认证仅由代理传输注入。模型 Authorization 在 HTTPS 隧道内送达上游。HTTP 明文目标会被代理读取，沿用既有目标准入限制。错误响应只保留枚举和必要状态码，禁止直接回显异常字符串、代理响应正文或完整 URL。
- 绝对期限覆盖等池、TCP、CONNECT、TLS、发送和等首部。保留首帧及提交后 idle 规则。写入是否发生不明时禁止重放，已发流帧后只关闭当前流。验证 CONNECT 慢响应和 TLS 换 socket 后 watchdog 仍能中止。

## N3

### 请求覆盖表

| 调用点 | 目标行为 |
| --- | --- |
| server.py / pools_http.py 中实际推理 | 每次尝试携带供应商 ID 和请求配置代。直连、池、桥接、流式共用决策 |
| cloud.py probe、cloud_handlers.py discover | 使用同一目标决策和受控传输，保留验证、超时、响应大小和重定向限制 |
| oauth.py、quota.py 的远端请求 | 已明确绑定的供应商按其策略，其他远端按全局。仅访问已有允许目标，回调回环直连 |
| pools_http.py 实发自调用、tray_state.py、引擎本机探针 | 使用明确禁代理且不跟随重定向的本机通道。自调用进入数据面后的下一跳独立决策 |
| npm、升级制品、引擎下载、部署搜索 | 独立用途，首版不接管。诊断页明确作用范围 |

### 故障归属

| 可证明的阶段 | 原因示例 | 处理 |
| --- | --- | --- |
| 本机策略校验 | proxy_missing、invalid_ca | 阻止发送，提示修复。不计模型失败 |
| 代理 DNS/TCP、CONNECT | proxy_connect、proxy_auth、proxy_denied | 记录代理失败。407 不重试。拒绝时按目标范围处理 |
| 已建立隧道后的目标 TLS | target_tls | 报证书或目标问题，不关闭证书校验，不扩大至其他供应商 |
| 已确认模型响应 | 上游 429、503 | 按 R2 现有预算与模型冷却执行 |
| 来源不明、写入不明、流已提交 | ambiguous、stream_broken | 保留阶段证据，不凭普通 502/503 推断代理故障，不重放有歧义的请求 |

记录出口类型、脱敏标识、失败阶段、配置代、请求是否已提交。HTTP 正向 407 与 CONNECT 异常分别测试。若底层异常丢失状态，返回通用代理握手错误，禁止靠不稳定字符串推测认证结果。握手失败释放本次模型试探占位，保留原健康代。请求内共享出口连接失败可跳过同出口后续候选；按目标拒绝只跳同目标。同一请求仅在明确零模型发送且 R2 允许时才尝试独立出口。禁止把原候选切到未经授权的直连。跨请求仅记录独立诊断，首版不新增后台试探或全局熔断器。

## N4

### 管理契约草案

在 [AF 原生契约](../../architecture/af-native-api-contract.md) 登载后接入。所有读面本机限定、no-store，写入和主动测试沿用受保护管理入口。

| 操作 | 输入 | 输出与失败 |
| --- | --- | --- |
| GET /admin/network | 无 | revision、保存模式、实际来源、覆盖状态、凭据已设标识、脱敏端点、restart_required |
| PUT /admin/network | expected_revision、受限配置、显式变更意图 | 锁内 CAS，校验通过原子写入并切代。409 重读，400 字段错误，失败保留旧代 |
| POST /admin/network/preview | 现有 provider_id、受限候选策略 | 返回将用出口和原因。无网络、无状态修改 |
| POST /admin/network/test | 已保存 provider_id、expected_revision、用户主动确认 | 只测已验证目标的连接阶段，限时限频。返回阶段、耗时和脱敏错误。禁止自由 URL 和模型生成 |
| atlasfabric doctor | 只读本机状态 | 区分当前终端和运行实例。实例不可达显示未知，禁止推断已生效 |

设置页分开展示保存值、运行值、配置来源和覆盖原因。脱敏占位符不得回写为凭据。敏感变更单独更新或清除，引用失败时保留原引用。文件更新可热切代，进程环境变化须重启。历史轨迹按当时配置代展示，预览标注当前代。关闭或撤销策略须明确说明受影响范围。

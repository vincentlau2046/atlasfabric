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
- N1 实现解析、校验、纯决策及未支持策略的外发保护。N2 才接全局出口，N3 开放供应商覆盖，N4 开放管理写入。提前写入未支持的非默认策略须明确报未支持，禁止伪装为生效。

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

## 实施补充 · 分版边界和并发一致性

### 各版本对外承诺

| 包 | 第一条可以执行的用户路径 | 暂不可用时的处理 |
| --- | --- | --- |
| N1 | 纯函数与内部诊断验证，旧安装推理直连 | 出现显式非默认策略时，受影响外发返回 policy_not_supported，管理与回环可用。不得仅显示预览结果后继续直连 |
| N2 | 通过进程环境或本机文件对直路、池路启用全局代理。人工写文件须重启读回 | 若启用代理而探测、发现、OAuth、额度等辅助入口尚未接入，阻止这些受影响的远端操作并列出原因。提前配置的供应商覆盖不得降为全局策略 |
| N3 | 全部声明范围复用统一决策。逐项替换 N2 临时阻止逻辑 | 未识别用途不得落到默认 urllib 环境选择。只有已明确独立管理的下载类入口可例外 |
| N4 | 设置页编辑、凭据管理、配置切代和连接诊断 | 页面必须能区分保存成功、被更高优先级覆盖和应用失败 |

N1 的不支持判定和 N2 的辅助入口拦截属于最低保护。每版从上版原件升级测旧配置、缺文件和超前配置。**“零代理请求”只能证明未命中该代理，须同时检查目标直连计数。**

### 配置与身份边界

- 明确区分未设置、空值、非法值。空变量去除空白后视为未设置。协议专用变量非空但非法时直接 blocked，不回落 ALL_PROXY。仅校验当前决策所需的环境条目，direct 和已确认本机调用不解析无关变量。非法 NO_PROXY 整组拒绝。仅独立的星号可全绕行，混合星号拒绝。
- 分开记录 mode_source、endpoint_source、bypass_reason、effective_generation。文件 revision 不能代表环境快照或凭据轮换后的实际代。代理端点、CA 或凭据变化都使连接代失效。一个请求固定代，旧代的重试只能在该代仍被允许时进行。管理员撤销凭据后阻止旧代新租约并标注原因。
- 示例中单一 credential_ref 只允许绑定一个规范化代理端点。若 http 与 https 指向不同端点且共用一个引用，拒绝保存并给出字段错误。禁止把 manual 的认证或 CA 隐式转给 environment。受信 CA 仅应用于选定目标 TLS 上下文，不全局污染直连信任根。
- 代理凭据沿用本机秘密管理权限，独立命名空间。N4 必须提供创建、轮换、清除入口。读面仅返回已设置状态和不可反查的引用标识。保存时明确 keep/replace/clear，禁止把掩码当输入。新凭据暂存 → 校验新代 → 锁内核对 expected_revision → 原子发布 → 旧代排空后清理无引用旧凭据。失败回收暂存，保留旧代。禁止在浏览器回传任意本机路径读取证书。
- 预览和测试均根据本机已登记 provider_id 取目标，服务端重新核准用途、协议、主机和端口。测试只用已保存配置，过期 revision 返回 409。直连检查本机 DNS/TCP/TLS；代理检查代理可达性和适用的隧道、目标 TLS。远端解析标记 delegated，未执行标记 skipped。HTTP 正向代理仅连通代理时禁止报告模型已可用。返回枚举，不返回商业域名、头、正文或异常原文。

### 传输审查和附加断言

1. 进程级上限按现有 UPSTREAM_MAX_CONNECTIONS / UPSTREAM_MAX_KEEPALIVE_CONNECTIONS 实施。基线 100/20，禁止每个代理各建 100/20。总预算计入所有代，连接额度在物理关闭时归还，流租约与物理连接单独计数。无余量时优先淘汰空闲连接；仍无余量按剩余期限等待。禁止持有注册表写锁等待网络或旧流结束。
2. _WatchBackend 的注册与线程和时刻相关。必须复用一条 keepalive 连接跨线程处理下一请求，注入旧请求迟到定时器及新请求慢首部。验证旧计时器不误关新流、新期限仍可中断复用连接。使用传输代和请求租约标识校验归属，不能只验证首次建连路径。
3. 对代理错误同时断言客户端状态、是否发到模型、模型占位、下一候选、费用及日志。建议使用既有错误信封，配置阻断或未支持返回 503，代理握手失败返回 502，期限耗尽返回 504。禁止透传 Proxy-Authenticate。代理 502 不可仅凭外层状态进入 R2 可重试集合；CONNECT 状态不可证时记录 proxy_handshake，内部阶段证据优先。
4. 明确未发送的代理失败不计 C1 尝试，写入不明保留 uncertain，确认模型响应才按原协议取量。R3 写入、requestlog 读取白名单、前端类型与导出过滤同时更新；新可选字段缺失的历史行显示“出口未知”。

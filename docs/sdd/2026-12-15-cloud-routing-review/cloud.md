# 云端配置复现卡与联合验收

返回 [执行顺序](plan.md)。A1–A6 归 Mac。vince-pc 负责把接口约束、共享文件写者和池侧复验写进 G1，按 R4 复验。不得双写同一实现文件。以下实验使用临时根、回环网关、合成凭据和桩上游。禁止使用个人配置或真实厂商。实测指基线网关，前端发现均为源码核查，尚无浏览器实测结论。

## 执行前检查

从仓根检查 git status、当前认领、Python >=3.11、Node >=22、依赖、可用端口和临时目录。先读 tests/_harness.py 的 GatewayFixture、tests/test_bridge_http.py 的 call、tests/test_pools_dataplane.py 的 _cloud 和 _pool。桩必须记录实际 method、path、模型及调用次数，鉴权仅断言方案和匹配布尔值。每例 finally 停桩、关网关、清临时根。

以下为单项命令示例，使用仓库已安装的开发环境。每条独立检查退出码。新增用例用真实节点名替换文件级选择。禁止用 tail 管道判断成功。

```bash
# 仓根，前端
npm --prefix packages/console test -- src/workbenches/CloudWorkbench.test.tsx
npm --prefix packages/console test -- src/features/cloud/CloudPanel.test.tsx
# 仓根，网关
cd packages/product/gateway
python -m pytest -q tests/test_cloud_http.py tests/test_cloud.py
python -m pytest -q tests/test_pools_selector.py tests/test_pools_admin.py tests/test_pools_dataplane.py
```

拆分后按新路径执行。Mac 本地未跟踪的 test_cloud_face_v1_prefix.py 不在基线，其他机器按 A2 建桩即可。长链先确认真实终态产物、监视器及停工报警，记录命令、退出码、用例数和末行。

## A1 刷新远端目录（C01、C02）

- 入口为 packages/console/src/shell/Shell.tsx → workbenches/CloudWorkbench.tsx。旧 features/cloud/CloudPanel.tsx 属兼容入口，两套测试分别执行。
- RED 先返回空 providers 候选，点击“刷新远端目录”。断言 POST /admin/cloud/discover 携带当前 provider 恰好一次，随后 GET /admin/cloud/providers 返回 candidates=[stub-a,stub-b]，页面出现两行，默认未启用。第二次改目录为 stub-b、stub-c，断言旧候选消失、已启用和手填项保留且去重。
- 基线 refresh 仅使 af-cloud-providers 查询失效，unionCloudModelIds(provider, []) 未读 candidates。旧测试只证明重取。保留重取测试，补请求体、顺序、可见行和实际勾选结果。
- GREEN 用 api/cloud.ts 的 cloudDiscover，处理业务状态后重读，区分候选和启用。检查切换提供方、连续刷新、旧请求晚到、单个与全部刷新重叠。禁止用重读 providers 冒充发现。

## A2 请求路径与鉴权（C03）

基线 cloud.py 的 upstream_face_path 返回完整 URL，proxy._upstream_url 会拼 base 路径与相对后缀。不能把完整 URL 当相对后缀传入。共享规范化规则，明确每个调用方需要的返回形态。覆盖 server.py 的 _handle_cloud_discover、直连 _handle_inference、池转发、provider-test 和 provider-update 探测。与路由线约定共享函数写者。

| 基线实测，OpenAI 上游 | 裸 base | 尾含 /v1 |
|---|---|---|
| 发现 GET | /models，少前缀 | /v1/models，正确 |
| 直连 POST，OpenAI 入站和 Anthropic 桥接 | 两者均为 /chat/completions，少前缀 | 待补测 |
| 池 POST，以上两种入站 | 待补测 | 两者均为 /v1/v1/chat/completions，重复前缀 |

RED 用 /prefix、/prefix/、/prefix/v1 和 /prefix/v1/ 四类 base。桩仅接受 /prefix/v1/models、/prefix/v1/chat/completions 或对应原生 /prefix/v1/messages，其他返回 404。逐格验证探测、保存、发现、直发、池发及双向桥，记录最终路径。保留自定义前缀。既有实测桩记录路径且宽松返回 200，路径错误不等于实测厂商返回 404。

另测仅接受 bearer 的 Anthropic 桩。provider-test 已传 anthropic_auth，更新时 probe 未传拟应用方案。要求探测、保存、实发使用相同的有效方案，覆盖缺省、显式 bearer、OAuth 选取与回退。禁止在解释接口实际选号。

## A3 发现结果与缓存（C04–C08）

- 实测先成功返回两个候选，再令桩返回 401。网关返回 HTTP 200、status=error、计数 0，旧候选仍有两个。指定不存在的 provider 返回 ok、0。兼容 CloudPanel.runDiscover 未检查业务状态，误把候选数写成可路由数。
- RED 分别模拟成功、空、部分成功、401、超时、过滤后为空、未知提供方、提供方禁用、无目录能力和仅 Anthropic 地址。断言实际请求次数、逐提供方结果、候选数据、用户提示和重试入口。失败不得展示成功或更新上次成功时间。错误只显示脱敏原因。
- 建议分别记录最近尝试、最近成功、状态和配置代际。旧结果可保留但标过期，切换地址、换凭据、删除重建同名提供方后旧结果不得覆盖新代。用事件屏障让旧发现最后完成。测试重启后临时候选清空、持久模型保留。
- 基线无后台轮询，discovery_enabled=false 也跳过手动请求。决策前先如实标明能力。推荐手动刷新独立于自动开关，未提供轮询时隐藏或禁用间隔设置。新增后台任务需单列裁决，禁止暗中引入定时外呼。

## A4 模型启停与属性

所有模型写入走 POST /admin/cloud/provider-models。基线实测如下。

1. 依次 enable、tag supports_vision=true、disable 同一模型。返回 200，routable_count=1，GET /v1/models 为空，原名 POST /v1/chat/completions 实际到桩且 200。tag 创建声明。当前工作台锁定声明行，此序列通过 API 复现。
2. 先启用并建池，再 add 同名声明并 disable。原名 200，池名 503。按 D2 签认后的口径写目标测试，禁止把现状差异直接当成已批准的行为变更。
3. add context_window=2048，再 tag 改 4096、max_output_tokens=200、price_input=0、price_cache_hit=0，重读仍只有 2048。再 tag context_window=null 仍未清除，均返回 200。兼容 AttrsModal 提交上述字段，网关 tag 只处理两项布尔能力。

GREEN 要求每个可编辑字段写后重读相符，区分未提交、显式清除、0 和 false。未知或不支持字段显式失败且无部分写。工作台 addModel、toggleModel 必须判断 postProviderModels 的 ok 和业务错误，失败保留输入、恢复勾选、显示原因。核对手填 add 是否应锁定，按 D2 决定。成功后复验目录、池引用和重启。

## A5 凭据与配置提交（优先处理）

实测使用临时 provider，读取指纹 F0，发起携带 F0 的 key_action=replace。探测桩在响应之前通过第二请求 enable 一个模型并确认 200，再放行探测。换键返回 409 config_conflict，临时托管密钥实际上已变为新值。基线 _handle_cloud_provider_update 在最终 CAS 之前调用 secrets_set/delete。

- RED 用同步事件重现上述顺序，设置超时并 finally 放行。预期 409、旧凭据仍有效、并发模型修改保留。对清除、配置写失败、凭据写失败、两次并发换键分别测试。只输出相等性，禁止输出真实值或完整请求头。
- 先提交事务设计，列出文件、锁序、失败补偿和中断恢复。网络探测在锁外，提交前重验配置和凭据版本。所有写者遵守同一边界。禁止先写密钥再无条件覆盖回旧值。恢复不得覆盖另一笔已提交修改。
- 单独换键也应使旧探测结果失效。当前 provider_fingerprint 哈希配置记录，不能证明密钥代际。推荐独立、无秘密的版本号。模拟换键成功后旧探测晚到、进程重启和外部凭据只读。

## A6 探测与跨页一致性

工作台 doProbe 仅传 name，网关按已保存记录探测。先编辑地址不保存再点探测，核实桩实际目的地。推荐明确标明“探测已保存配置”，草稿变化时隐藏旧结果。若要探测草稿，须先确认凭据跨域约束。保存失败保留输入。提供方、模型或凭据变动后检查 af-cloud-providers、af-pools-catalog、客户端模型列表和试算，验证回到旧页面也展示最新结果。

## 联合验收

每例按用户动作 → 请求 → 写入 → 重读 → 下游消费 → 实际上游 → 重启 → 失败回退留证。无写入等不适用项写明原因。测试夹具只用合成信息。UI 门禁按仓规四视口、双主题。

| ID | 动作 | 必须核对的结果 | 责任 |
|---|---|---|---|
| U01 | 新增厂商 | 重读一致，指定模型真实推理到桩 | Mac |
| U02 | 刷新远端目录 | 上游 GET 次数、候选增删、错误与过期提示 | Mac |
| U03 | 启用候选 | 客户端可见、原名调用命中 | Mac |
| U04 | 停用模型 | 按 D2 逐查原名、别名、发布和池 | 双端 |
| U05 | 手填模型 | 按 D2 核对管理入口、直调、入池和重启 | 双端 |
| U06 | 修改地址 | 新请求命中新桩，旧缓存失效 | Mac |
| U07 | 更换凭据 | 成功后新代可用，409 和写失败无副作用 | Mac |
| U08 | 编辑能力及属性 | 重读、清除、零值、视觉选择一致 | 双端 |
| U09 | 双协议调用 | 直发、桥接、池的路径、模型与鉴权 | 双端 |
| U10 | 创建池并请求 | 目录、写入、重读、试算、解释、实发、记录 | vince-pc |
| U11 | 上游失败 | 明确原因、回退顺序、最终落点、重试 | 双端 |
| U12 | 重启网关 | 配置与凭据保持，临时候选状态如实展示 | 双端 |

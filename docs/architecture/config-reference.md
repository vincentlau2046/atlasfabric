# AtlasFabric 网关配置参考（CLI 与配置域）

状态：0.1.9（Task 8 / 计划 §A3）。本档是网关配置域的字段参考与操作手册；配置的
交付形态 = 本档 + 包内模板（`atlasfabric_gateway/config_templates/`），**不是实例
配置本身**——配置不是代码：实例配置不进 git/PR 流，仓内只有模板与文档。

## 配置根布局

数据根（`--root`，缺省解析序 `--root > $ATLASFABRIC_HOME > ~/.atlasfabric`）：

```
<root>/
├── config/            # 实例配置（0600，网关写路径一致）
│   ├── profiles.json      # 上游档案：模型/kind/凭据引用/接入声明（可携带域）
│   ├── bindings.json      # 端点绑定：真实 URL + host_scope（机器绑定域）
│   ├── keys.json          # 网关鉴权 key（存储形态零明文，见下）
│   ├── engines.json       # 本机引擎档案（能力包写入）
│   ├── security.json      # 数据面 policy（all|off；null ≡ all）
│   └── health.json        # 健康探测间隔
├── secrets/           # 凭据槽位（0700，仅属主可入）
│   ├── upstreams/<名>     # 上游 API key 明文（credential_ref 解析目标）
│   └── keys/<id>          # 网关鉴权 key 明文（A2 外移后）
├── data/              # 观测/账本数据
└── logs/              # 运行日志
```

分层裁决（0.1.9 A1）：**profiles 可携带、bindings 机器绑定**。跨机迁移时 profiles
可整体拷走，bindings 必须逐机重写（`host_scope` 恒为 `"this-host"`，写路径强制）。

## init：零起点脚手架

```bash
python -m atlasfabric_gateway init [--root DIR]
```

- 从包内模板生成 `config/{profiles,bindings,keys,health}.json`（0600）与目录骨架
  （`secrets/` 0700），输出 JSON 摘要（`created` 列表）后退出；
- **已有任一实例配置即拒绝**（exit 5，`{"error": "config_exists"}`）——init 不覆盖、
  不触碰既有值；文件级 O_EXCL 防竞态；
- init 是纯文件脚手架：不触发 0.1.7 迁移、不写 secrets（迁移归网关首启持锁执行）；
- root 解析与网关同一函数（`config.resolve_root`）：`--root > $ATLASFABRIC_HOME >
  ~/.atlasfabric`，init 不另造。

退出码：0 成功；5 已有配置；2 参数错误（argparse）。

模板内容即字段参考：示例条目一律 `enabled: false`、占位端点
（`https://your-provider.example/openai`）、合成示例 key（`REPLACE-ME-*` 全大写
占位，非凭据形值）——拷贝即用不会劫持路由，已知占位 key 因 `enabled=false`
不构成可用凭据。防回归断言（`tests/test_scaffold.py`）扫描模板与仓：不得出现
`sk-` 形密钥、非占位端点，仓与制品零实例配置。

## profiles.json（上游档案，可携带域）

PUT payload 形态（`PUT /admin/profiles`，与 `_validate_profiles` 同一校验）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `kind` | `"engine"` \| `"cloud"` | 本机引擎或外部云端 |
| `models` | 非空字符串列表 | 对外宣告的模型 id |
| `credential_ref` | `null` \| `"upstreams/<名>"` | secrets 相对名；**禁止指向 `keys/` 域**（网关鉴权域隔离） |
| `ingress` | `{"openai": bool, "anthropic": bool}` | 接入端声明，不从端点推导 |
| `enabled` | bool | 档案开关（模板示例恒 false） |
| `source` | `"builtin"` \| `"if-import"` \| `"user"` | 来源 |
| `note` | string（可省） | 自由备注 |

未知字段 fail-closed 拒收。id 须单安全段（字母数字开头，限 `[A-Za-z0-9._-]`）。

**凭据写入——write-only key 通道（0.1.9）**：PUT `/admin/profiles` 的条目可附
write-only 字段 `key`（非空、无控制字符）：校验通过且 CAS 成功后明文写入
`secrets/upstreams/<profile-id>`，条目落盘为 `credential_ref: "upstreams/<id>"`。
`key` 与外部 `credential_ref` 并存 → 400（一档一凭据，写通道不允许指错槽位）。
响应从不回显 key。手工等价：`secrets/upstreams/<名>` 放明文（0600）。

凭据缺失即 fail-closed：`credential_ref` 指向的槽位不存在 → 上游请求不带鉴权头
→ 由上游 401 拒绝，网关不静默降级。

## bindings.json（端点绑定，机器绑定域）

PUT payload 形态（`PUT /admin/bindings`，与 `_validate_bindings` 同一校验）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `openai_base_url` | http(s) URL | OpenAI 兼容端点（必填） |
| `anthropic_base_url` | `null` \| http(s) URL | 缺省 null = 网关桥接 Anthropic 协议到 openai 端点；填 URL = Anthropic 端点直通 |
| `host_scope` | `"this-host"`（恒定） | 机器绑定标记，其他值拒收 |

binding id 必须与 profile id 同名（一一对应）。

## keys.json（网关鉴权 key）

**PUT payload 形态**（`PUT /admin/keys`）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 单安全段 | 派生 secrets 槽位 `keys/<id>` |
| `key` | 非空字符串 | 明文（仅出现在 PUT 请求；存储被剥除） |
| `name` | string（可省） | 展示名 |
| `enabled` | bool（可省） | false 与过期 key 一律拒绝鉴权 |
| `expires_at` | ISO 8601 带时区（可省） | 过期即拒 |

**存储形态（A2，读侧零明文）**：`key` 明文只在 `secrets/keys/<id>`（0600），条目
落盘为 `{ref, key_digest}`（key_digest = sha256 前 16 位，识别/对账用，非凭据）。
init 模板中的 payload 形示例条目在网关首启被 `migrate_legacy_keys` 自动收敛为
ref 形（幂等；原文件存 `.bak` 作回滚材料）。

数据面鉴权：`Authorization: Bearer <key>`；`security.policy` 为 `off` 时跳过鉴权
（仍记账），`all`/null 恒鉴权。

**引导（首启零可用 key）**：init 后实例没有任何可用 key（模板示例条目
`enabled: false`，永不通过鉴权），数据面对所有请求 401——这是既定的
fail-closed 姿态，不是锁死：回环 admin API 无鉴权，首启后先建第一个 key
再接入客户端：

```bash
curl -X PUT http://127.0.0.1:9200/admin/keys \
  -d '{"revision": 0, "keys": [{"id": "default", "key": "<自定随机值>"}]}'
```

## health.json

```json
{"interval_s": 60}
```

健康探测间隔（秒），5–3600 整数；缺省 60。文件存在即 fail-closed 校验
（损坏/越界/未知字段拒读——探测节拍错了宁可不启动）。

## 写路径语义：CAS 与并发

所有 `config/*.json` 写经 **revision CAS**：请求携 `expected_revision`，落盘前
核对；不匹配 → **409**（零副作用，不写半份）。读回 `revision` 递增后重放。
单实例由启动锁（exit 4 = 锁占用）保证单写者；控制台并发写防御（stale 编辑
拒存）在 0.1.9 前端层同语义实现。

## 引擎生命周期与安装桥语义（块5/5a）

**进程归属分类**（`classify`，探测口进程表）：`owned`（本网关启动并持有）/
`foreign`（端口被其他进程占用）/ `stopped`（无监听）。

**就绪三态**（健康探测，两方同源）：`starting`（端口已监听、HTTP 健康未就绪）→
`healthy` → `unreachable`（端口未监听/探针不可达）。本地路由就绪 = classify 为
`owned` 且健康态为 `healthy`（A-ENG2 就绪门）；非就绪/过渡态按语义层分别拒绝：
`switching` 为网关全局切换窗（路由面 503）；`sleeping` 为引擎域休眠
（503 `engine_sleeping`）；`removing` 为能力包卸载 stage（503 `pack_uninstalling`）。
不静默转发。

**生命周期动作**：`/admin/engines/<id>/{start,stop,sleep,wake,adopt}`。互斥并发
持有 → **409**（生命周期操作冲突，稍后重试，入异常账）。

**配置变更不自动重启（漂移可见）**：`PUT engines` 声明变更不触发进程重启；
owned 引擎声明被改 → `engine_spec_drift` 诊断事件；声明被删而引擎仍运行 →
`engine_spec_removed_drift`（对称形态）。实发继续按旧进程直至显式 stop/start。

**孤儿卸载收敛**：卸载序列 `removing → 停引擎（尽力）→ CAS 移除 → removed`。
中断残留的 removing 记录（无 worker）由 reconcile 收敛：先收集计划、engines CAS
成功后才改记录落盘；CAS 耗尽 → `converge_incomplete` 留痕，下轮重试。收敛后
对应引擎路由不再永久 503（收敛窗内按 `removing` 语义拒绝接流）。

**安装桥（能力包）**：门禁分层——manifest fail-closed 校验（未知字段拒绝、
platforms 白名单、peak_memory_mb 必填）在 `validate_manifest`（目录加载即拒）；
`admit` 做平台三态判定 + 参数/内存/磁盘策略门（fail-visible 告警事件随行）。
已装或在装重复安装 → 409；`removed`/`failed` 为终态（failed 行重装即恢复）。
manifest 经 `build_engine_spec` 生成引擎声明后走上述引擎生命周期。

## 迁移与回滚（0.1.7 → 0.1.9）

- 0.1.7 旧 `config/upstreams.json`（单文件混合 profiles+bindings+明文 key）在
  网关首启自动拆分为 profiles + bindings + secrets；原文件改名 `.bak` 保留；
- 0.1.7 回滚：恢复 `.bak` 即旧读路径成立（迁移写序：secrets → .bak → 原子改写，
  中断重跑幂等收敛）；
- 旧 `IFF_*`/`MACFABRIC_*` 环境变量一律不参与 root 解析。

## 相关文档

- 吸收/分层设计：`docs/architecture/slot-12-config.md`
- 迁移审视规则：`docs/architecture/migration-review.md`
- OpenAPI 契约（API 唯一事实源）：InferFabric 仓 `api-spec/openapi.yaml`

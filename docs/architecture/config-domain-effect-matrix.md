# 配置域读写者与生效矩阵（块1 T6，2026-12-08）

依据：定稿路线图 §1.2 审查表四行（profiles/bindings/secrets、keys/security、
health、engines/packs）+ 块1 实现与裁决（SDD ledger
`docs/sdd/2026-12-08-config-commit-and-effect/progress.md`）。本文回答一个问题：
**每个配置域，谁能写、谁在读、改动何时生效**——热生效 / 按周期 / 需重启三种
结果必须可区分；手动刷新网页不能代替后两者。行内语义以实现为准，代码定位写
函数名（行号随分支漂移）。

## 矩阵

| 域（盘上位置） | 写入者 | 读取者 | 生效时点 | 中断/冲突语义 |
|---|---|---|---|---|
| **profiles**（`config/profiles.json` + `secrets/upstreams/<pid>`） | 控制台路由页（`PUT /admin/config` 组合提交或 `PUT /admin/profiles` 单域）；持明文方（CLI/导入）走单域全量 PUT | 数据面（`read_effective_upstreams` 有效代快照）；管理面 GET（含 instance + config_version） | **热生效**：提交成功后首个新请求即新代；在途请求保持捕获代（不换目标不换凭据） | JSON 三域先落定、明文后置（fail-closed：中断 → 上游 401 显性失败，重试收敛）；校验失败/409 零写入 |
| **bindings**（`config/bindings.json`） | 同上（组合提交或单域 PUT） | 同上 | **热生效**（同 profiles；端点+凭据同代替换，只允许旧+旧或新+新） | binding→profile 跨域校验在锁内终审：提交 profiles 时以 candidate 全集为准，删除不得留悬挂 binding（S1/test_r7） |
| **keys**（`config/keys.json` + `secrets/keys/<id>`） | 控制台设置页按意图写（`POST /admin/security/keys` 生成、`/admin/security/keys/revoke` 吊销）；持明文方走 `PUT /admin/keys` 全量替换；组合提交可携 keys 域 | 数据面鉴权（每请求与有效上游**同锁同代**读全——S2 修复）；管理面 GET 只回脱敏元数据（`{id, ref, name?, created_at?}`，明文与 key_digest 永不出 HTTP 面） | **热生效**：吊销后新请求 401 且不转发；已入场请求按既定语义完成（不声称终止活动流） | GET 明文缺失 = 旧形兼容回落；意图写由服务端生成值并一次性回显 |
| **security（policy）**（`config/security.json`） | 管理面（既有 /admin/security 面） | 数据面鉴权（每请求读 policy） | **热生效**（逐请求读，无缓存） | policy off 跳过鉴权仍记账；enabled=false/过期拒绝 |
| **health**（`config/health.json`，仅 `interval_s`） | 无 HTTP 写面——用户手改文件 | 监视器**构造时读一次**（make_server） | **需重启网关进程**；`/api/status` `health_probe` 回执明示（`hot_reload: false` + note，不显示为即时生效） | 探测节拍按 interval 周期（假时钟可验）；失败指数退避 2^n 封顶 16×；损坏 fail-closed（装载校验拒绝 5–3600 之外值） |
| **engines / packs**（`config/engines.json`、packs 账本） | 管理面引擎域（声明写、异步安装、启动/停止） | 引擎管理器（进程内单实例） | **声明 ≠ 运行值**：声明-only 变更只在显式重新部署后成为运行值；UI 刷新从不动引擎（块1 T7 钉语义） | 卸包 stop 前校验所有权；stub 期间改声明 → 卸包报冲突并保留新声明（T7） |
| **cloud providers**（`config/cloud.json`） | 云端页 | 数据面 cloud fallback（模型未命中上游时逐请求解析） | 热生效（逐请求读） | 连接测试结果会过期——测试 A 时改输入为 B，A 的迟到响应不得放行 B（WebUI 审视项，块2 范围） |

## 有效代与组合提交（本块新增语义）

- **`PUT /admin/config`**：`{expected: {域: revision}, profiles?, bindings?, keys?}`
  ——出现的域全量替换（与单域 PUT 同形同校验），`expected` 只须覆盖提交域
  （子集语义，T2-a）；校验阶段零写入；CAS 预检任一 stale → 409 回执三域
  current、零写入；跨域校验锁内终审（S1）；写序 profiles→bindings→keys
  JSON 先行（F2 重排：凭据发布域 keys 最后落笔——前两域被外部直改抢先冲突
  时零写入、不落已发布凭据；keys 冲突则回滚已写域，见「外部直改」节）、
  明文与孤儿清理后置（S3）。
- **代令牌**：`cfg-<inst8hex>-p<rev>-b<rev>-k<rev>` + 三域 GET/版本端点
  （`GET /admin/config/version`，no-store）。实例标识每进程唯一——重启/回滚
  后客户端按实例+版本重取基线，不得跨实例比较单调数字（T4-a）。
- **快照一致性**：管理读（三域 GET + 版本端点）与数据面（鉴权+路由）均持
  `_ADMIN_WRITE_LOCK` 读全；三域写方中组合提交与单域 profiles/keys PUT 持锁，
  其余管理写方（单域 bindings PUT、security 密钥意图写、engines/packs、
  importer）不持进程锁、靠域文件 CAS 串行——楔入组合提交窗只会令后续域 CAS
  失败（→409/F2 回滚），进程内无组合提交半代可见；未持锁写方自身的跨域偏斜
  属单域旧 API 语义（见「外部直改」节末），不属本不变量。

## 外部直改（T8，已实现）

不持进程锁的盘上手改（进程锁不覆盖外部写，预检与写入两阶段皆然）：预检期被
抢先 → 任一 stale 整笔 409、零写入；写入窗被抢先 → 已写域按磁盘现 revision
CAS 回滚（F2：内容还原、revision 合法前进不复位）——干净回滚回执 409 与磁盘
一致，回滚再被抢先 → 503 `partial_commit_rollback_failed` 显性半代回执（以
`GET /admin/config/version` 核对后处置）。识别与诊断（T8）：

- **写基线**：每次 CAS 写成功落 `config/.integrity.json` 侧车
  `{域: {revision, digest}}`（digest = 域体规范 JSON 的 sha256）。基线只服务
  诊断、不是第二事实源——基线更新失败不回滚域写，诊断退化为 unknown。
- **诊断面**：`GET /admin/config/version` 带 `integrity` 字段，逐域
  `ok / unknown（无基线可核：新根、升级前存量、文件未部署）/ external_versioned
  （revision 前移：合法外部原子替换，可识别、版本令牌照常前移、不阻断提交）/
  external_unversioned（内容变、revision 未变：坏候选）/ corrupted（文件损坏，
  fail-closed 挡读取）`。诊断面永不 500：损坏域 revisions 该域 `null` +
  `cfg-<inst>-degraded` 令牌（有效代不可信的可识别形态），engines 一并覆盖
  （同一外部直改边界；不在 config_version 令牌内）。
- **坏候选门禁**：组合提交（PUT /admin/config）在 CAS 预检后整笔拒绝未提交域
  处于 external_unversioned 的提交（400 指名该域 + 修复路径）；**同代提交该域
  （全量替换）即重建基线**。提交域不受门禁约束（全量替换天然重建基线）；
  单域 PUT 不做门禁（旧 API 兼容，记账缓议）。
- 单域 bindings PUT 无跨域校验系旧 API 兼容语义（组合提交才做完整校验）；是否
  收紧单域语义归后续块裁决。
- 残余边界（记账，Mac 评审 §3-1）：外部 CAS 写者若恰好楔入「本端回滚写回该域」
  的亚毫秒窗内，其提交会被回滚静默还原（lost update 无通知）——仅外部工具可触；
  integrity 侧车随每次 CAS 写（含回滚）记录，诊断与盘上内容始终一致。

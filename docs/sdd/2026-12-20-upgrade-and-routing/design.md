# 升级与路由可靠性 · 技术设计

[需求规格](requirements.md) · [任务清单](tasks.md) · [验收规约](acceptance.md)

接口与存储字段为拟议契约。实施前按 [总纲](plan.md) 评审，具体平台步骤见 [升级设计](phase-1.md) 和 [路由设计](phase-2.md)。

## U1

FR-01 至 FR-03。启动器读取实际安装前缀和数据根，网关报告 running、runtime，页面从构建产物读取 page_version。更新检查按固定包名从官方 registry.npmjs.org 异步取 latest，记录 checked_at 与 stale。GET /admin/upgrade/status 只读缓存，POST /admin/upgrade/check 合并同轮刷新。值缺失使用 null 并附原因。候选计划记录源版本、目标、包摘要、平台、实例和兼容证据；任一阻断项存在时 eligible=false。

## U2

FR-04 至 FR-07。CLI 和管理入口复用一个计划验证器。监督服务在 npm 包目录外持有任务，对规范化安装前缀和数据根依次加锁。任务记录 job_id、幂等键、计划摘要、步骤、原管理器、备份引用、回退次数和脱敏错误。外部动作前持久化意图，动作后记录观测值。重启先核对包、监听实例及服务归属，再决定续办步骤。

```mermaid
stateDiagram-v2
    [*] --> prepared: 用户确认并校验
    prepared --> rehearsed: 新旧包离线试跑
    rehearsed --> draining: 冻结新写入
    draining --> backed_up: 排空与备份通过
    draining --> cancelled: 超时或备份失败后恢复旧服务
    backed_up --> switching
    switching --> verifying
    switching --> rolling_back: 安装失败
    verifying --> committed: 本地硬检查通过且决定已落盘
    committed --> succeeded: 幂等恢复管理器与写入
    verifying --> rolling_back: 验证失败
    rolling_back --> rolled_back: 旧版复验通过
    rolling_back --> recovery_required: 救援接管
```

准备或试跑失败时旧服务继续运行，任务以 failed_precheck 结束。切换前恢复旧服务失败时转 recovery_required。持久化 committed 后只允许向前恢复接入，即使尚未记录 succeeded。回退使用单一持久化身份，停新、回装旧包、恢复 runtime、起旧、复验逐步记录意图和结果。重启后续办同一次回退，结果或归属无法核验时进入 recovery_required。保留备份清单和独立救援命令。

升级器使用包外的用户级监督服务和本机任务目录。仅传递执行计划所需的标识和路径，凭据由受管实例按原有路径读取。任务日志禁止写入凭据。源 tgz 与 SHA256 存入独立私有缓存，成功升级后至少保留最近一份已验证的回退包，活动任务引用的包不得清理。兼容性由实际双向演练和覆盖配置清单证明，证据绑定双包摘要、平台、数据格式及冻结快照的配置代次。版本号或 registry 元数据无法单独证明兼容性。

## U3

FR-08、FR-09。POST /admin/upgrade/jobs 仅接受服务端计划标识、幂等键和本次真实验证选择。监督服务接管后返回 202 与 job_id；相同请求复用原任务，目标变化或锁冲突返回 409。GET /admin/upgrade/jobs/{id} 返回阶段、最后更新时间、终态和独立的客户端验证结果。浏览器断线仅重试读取，旧服务缺接口时显示本地查询方式。真实调用前持久记录授权已消费，结果未知时禁止自动补发。

## R1

FR-10、FR-11。由运行快照一次性派生状态，GET /admin/pools/status 追加可选 health。按 scope、reason_code、observed_at、remaining_ms 和 probe_in_flight 表达证据。停用、冷却、可试探、异常、健康、未知按阶段二定义展示。准入仍由 select_pool 决定。读取和倒计时均无写权限。

## R2

FR-12 至 FR-14。run_attempts 在真实业务路径对到期键调用 claim_probe。按键与当前代次核验完成事件，异常或部分占用释放已取得名额。旧结果不得清除更新的冷却。每次等待或传输后重算预算，响应已提交则终止回退。按 [故障矩阵](phase-2.md#r2) 逐类验证。

## R3

FR-15 至 FR-17。预览使用当前配置快照，真实尝试由 AttemptRecord 与 AttemptOutcome 汇入 build_pool_summary。存储当时的配置代次、顺序、原因码、等待、提交标记和最终落点。旧记录缺值显式标记，响应按目标协议校验。升级与路由均使用字段白名单、长度上限和脱敏错误。管理接口沿用本地权限和同源校验，响应 no-store，受限调用隐藏敏感详情。

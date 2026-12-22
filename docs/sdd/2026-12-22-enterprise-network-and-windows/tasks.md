# vince-pc 实施任务单

[追踪矩阵](requirements.md) · [验收样本](acceptance.md) · [交付顺序](release-plan.md) · [回执](progress.md)

每次只领取一节。每节须同时执行[补充回归](acceptance.md#补充回归)，核对阶段设计末尾的实施补充。以下路径中 G 为 packages/product/gateway/atlasfabric_gateway，测试目录为 packages/product/gateway/tests，B 为 packages/product/bin，C 为 packages/console/src。新增文件与命令均为实施目标。开工先在当前 main 定位等价入口，已有逻辑优先复用。

## T-27

- [ ] RED 新建 test_egress_policy.py，固定进程环境但移除配置，断言直连。再显式 environment 要求解析 HTTPS_PROXY。用拒绝网络的桩保证纯决策。
- [ ] GREEN 落 G/network_config.py 与 G/egress_policy.py，分开 schema、环境快照、目标规范化与选择。先按 [N1](phase-6.md#n1) 实现逐行真值表，再接只读诊断内部接口。
- [ ] 检查损坏配置、未知模式和环境冲突不能变成隐式直连。对照 [AC-27](acceptance.md#ac-27)。接通未支持策略的外发保护并执行 AC-27i。本版禁止展示“代理已启用”。

## T-28

- [ ] RED 扩展 test_proxy_httpx.py、test_proxy_first_frame.py，使用两个外观相同、路径可区分的测试出口。先证明仅改 trust_env 无代理流量。
- [ ] GREEN 改 G/proxy.py 的传输工厂、租约及关闭逻辑，再接 G/server.py、G/pools_http.py 全局决策和默认客户端。先普通请求，再 CONNECT 和 SSE，最后故障取消与并发切代。
- [ ] 对照 [AC-28](acceptance.md#ac-28)。复核超时总预算、未发送证明、认证隔离与连接释放。按 N2 最低保护拦截尚未迁移的受影响辅助请求。缺 N3 归因时代理错误按保守终态处理，禁止写模型冷却。

## T-29

- [ ] RED 共享代理的 A/B 与不同出口 C 组成三候选池。注入 407，捕获模型冷却、试探、计费和代理计数变化。
- [ ] GREEN 为每次尝试传递供应商上下文。按 [覆盖表](phase-6.md#n3) 逐个替换隐式网络调用，复查云探测、发现、OAuth、quota 和本机实发。复用 R2 的重试决策和 R3 的脱敏轨迹。
- [ ] 对照 [AC-29](acceptance.md#ac-29) 验证错误作用域。若无法证明故障来源，保留 ambiguous。禁止按错误文本或单个 5xx 推断。

## T-30

- [ ] RED 为未授权写、预览有副作用、并发覆盖和凭据回显分别加契约负例。Vitest 覆盖保存值与运行值不同。
- [ ] GREEN 先登记 [管理契约](phase-6.md#n4) 并补防漏测试，再接 C/workbenches/SettingsWorkbench.tsx、CloudWorkbench、PoolsWorkbench、UsageWorkbench 与 B/atlasfabric.cjs 的 doctor。
- [ ] 对照 [AC-30](acceptance.md#ac-30)，完成 Mac/Linux 本地代理端到端演练和 S1 导出排除验证，附 N1–N4 全链路回执。

## T-31

- [ ] RED 扩展 B/lib.test.cjs 和构建清单测试。验证 win32+x64 选择、缺件拒绝、摘要不符及路径穿越。
- [ ] GREEN 固定 Windows 依赖清单，改 scripts/build-product.mjs、B/lib.cjs、归档审计及平台矩阵。增加 Windows 原生 PowerShell 冒烟入口，先测同一 tgz 的离线安装和模块导入。
- [ ] 对照 [AC-31](acceptance.md#ac-31)。未取得两类 Windows 机器回执时标记阻塞。禁止用平台字符串 mock 代替实际执行。

## T-32

- [ ] RED 扩展 test_locking.py、B/spawn.test.cjs、B/status.test.cjs。先用桩拦截危险终止调用，使用自建哨兵进程验证同 PID 异身份。禁止对真实用户进程试杀。
- [ ] GREEN 先实现平台层、ACL、root 互斥与实例握手，再迁移 G/locking.py、G/engines.py、G/__main__.py、B/atlasfabric.cjs，最后开放 Windows CLI 启停。
- [ ] 按 [AC-32](acceptance.md#ac-32) 实测身份冲突、残锁、端口冲突和重启。停机后逐项检查锁、端口、进程与退出码。

## T-33

- [ ] RED 用可控时钟和假网关逐项覆盖 [状态表](phase-7.md#win3)，包括退避中 stop、维护中崩溃、宿主重启及上游断网。
- [ ] GREEN 构建 Go 原生宿主、控制管道、Job Object、状态持久化和滚动日志，接入打包清单与 CLI。用真实 Gateway 替换假子进程再测。
- [ ] 按 [AC-33](acceptance.md#ac-33) 记录每次拉起时间及 PID 代次。检验手动与监督模式不会同时接管。无证据时禁止静默退回无监督模式。

## T-34

- [ ] RED 使用普通账户验证登录前后环境差异、重复 enable、组策略拒绝、退出托盘、停服和多会话登录。
- [ ] GREEN 注册专属任务并实现查询撤销。托盘复用既有状态协议，管理动作走受保护管道。N4 诊断读取宿主和 Gateway 的实际配置来源。
- [ ] 对照 [AC-34](acceptance.md#ac-34)，保留一次真实注销/登录和一次重启后登录证据。检查任务参数、日志、跨机导出中均无秘密。

## T-35

- [ ] RED 在准备、维护、备份、指针替换、启动验证、提交和回退处逐点中断。先复现一次被占用 DLL 及一次启动后失联。
- [ ] GREEN 接入 U2 的 Windows 管理器适配层和 U3 续查，处理并发确认、维护所有权、一次回退和恢复阻塞。按 [WIN5](phase-7.md#win5) 校验清单和指针。
- [ ] 对照 [AC-35](acceptance.md#ac-35) 以相邻可用制品完成升级、失败恢复、卸载重装。回填 Windows、Mac、Linux 三平台结果与未验证项。

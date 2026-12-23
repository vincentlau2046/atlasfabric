# 逐版交付与回退清单

[开工总纲](plan.md) · [任务单](tasks.md) · [验收](acceptance.md) · [交接台账](progress.md)

前序 S3 预计 0.1.65（T-09 D3 顺延 0.1.53 后等量移位）。每行一个产品 PR、一个 patch。下面是建议号和分支，实际版本以合入顺序为准。热修或拆包后，按最新 main 产品 patch + 1 重排当前及后续行，保留 FR/T/AC 编号。工作包顺序不随版本变化。已占号时先核对主线、tag、在途发版和 npm，禁止复用。

| 建议版本 | 包 / 任务 | 前置 | 分支建议 | 对外能力上限 | 失败时的恢复动作 |
| --- | --- | --- | --- | --- | --- |
| 0.1.66 | N1 / T-27 | S3 双向验收 | feat/egress-policy | 配置解析、内部预览及未支持策略保护 | 撤回解析改动，保留本机文件，阻止未支持模式 |
| 0.1.67 | N2 / T-28 | N1 | feat/egress-transport | 全局推理出口，阻止未迁移的受影响辅助请求 | 恢复有效代。旧版缺代理能力时先阻止外发，禁止降级直连 |
| 0.1.68 | N3 / T-29 | N2 | feat/egress-routing | 供应商覆盖、辅助请求、独立错误归属 | 还原上代映射并复验每个出口，无法表达原策略时阻塞 |
| 0.1.69 | N4 / T-30 | N3 | feat/egress-settings | 管理、诊断、受控测试 | 撤回视图，保留受保护配置和已验证的运行代 |
| 0.1.70 | WIN1 / T-31 | N4 阶段验收 | feat/windows-runtime | Windows 运行时预检 | 仅清除未提交临时目录，保留其他平台资产 |
| 0.1.71 | WIN2 / T-32 | WIN1 | feat/windows-lifecycle | 手动 CLI 启停 | 安全排空，保留数据，回到仅诊断能力并说明服务不可用 |
| 0.1.72 | WIN3 / T-33 | WIN2 | feat/windows-supervisor | 单实例守护、有限恢复 | 核验宿主已退、锁释放后由用户明确恢复 WIN2 手动模式 |
| 0.1.73 | WIN4 / T-34 | WIN3 | feat/windows-session | 登录任务、托盘、代理环境 | 撤销本产品任务和托盘，复验手动守护 |
| 0.1.74 | WIN5 / T-35 | WIN4 | feat/windows-upgrade | 升级、恢复与卸载验收 | 同事务单次回退，证据不足时保留两代并转人工恢复 |

## 增补放行规则

- 每版核对[新增回归](acceptance.md#补充回归)对应行。N1–N4 以[网络设计](phase-6.md)末尾的分版保护表为准，至少分别记录代理、目标直连和模型收包计数。
- WIN1–WIN5 按[平台设计](phase-7.md)末尾的控制权交接表核验，记录发起端、宿主和目标代的协议能力。WIN5 首发将隔离切换、手动安装、正式渠道跨版分别登记，正式渠道待验证项明确下一次兼容发布的接手人。
- 平台适用性按实际实现声明。缺 Windows 执行机、权限、候选原件或前置证据时写明阻塞，不得以模拟结果放行。前五阶段的授权记录不得自行延伸到后续版本。

## 开始与合入

1. 按[双机协议](../../dual-machine-collaboration.md)先读 inbox，查 PR 路径和认领冲突，fetch 后从明确的 main SHA 新建独立 worktree。首个 WIP 推送即开 draft，正文首行填写 `owner: vince-pc | block: <包名> | base: <完整 SHA>`。实施人以认领板为准。
2. 核对本版依赖及 AC，写最小失败样本，留存预期失败与真实退出码。实现通过后复跑同一用例和前序相关回归。未实现入口在发布说明、CLI 和控制台均明确能力范围。若不能安全独立发布，先评审重拆。
3. 原生端点同步[原生契约](../../architecture/af-native-api-contract.md)及防漏测试；迁移端点同步 api-spec/openapi.yaml 并生成类型。新增配置域验证缺文件、旧版回读、升级回退与 S1 排除。指标和日志不得包含真实身份或认证信息。
4. 合入前重新 fetch，必要时由主写合入最新 main 后复验。按 [CLAUDE.md](../../../CLAUDE.md) 更新产品 package.json、网关 pyproject.toml、网关 `__init__.py`、根 package-lock.json 和双 CHANGELOG。Linux 整体评审、Mac 交接终审、重大变更独立交叉评审及 CI 均需覆盖最终提交。仅由用户或该次指定端合并。

## 测试命令与证据

从仓库根目录分项运行。先检查工具、依赖、可用端口、磁盘与临时根。下列为基线命令，实施时复核脚本。新增的测试文件须明确加入对应 suite。每条命令分别记录日志、时间和退出码，失败即定位。长任务记录心跳、截止、真实终态和停工报警。

```sh
node --test packages/product/bin/*.test.cjs
(cd packages/product/gateway && python3 -m pytest tests -q)
npm run lint
npm run typecheck
npm test -w @atlaswork/atlasfabric-console
npm run build
npm run e2e:playwright -w @atlaswork/atlasfabric-console
bash scripts/acceptance/product-e2e.sh
```

- N1–N4 每版跑网关定向、全量和双端产品验收。涉及 CLI 和控制台即加对应套件。N4 阶段出口覆盖 1440×900、1280×800、834×1112、390×844 × 明暗主题及 N1–N4 所有 AC。
- WIN1 起保留原 Mac/Linux 双端门禁，新增 Windows 10/11 x64 的真实执行证据。WIN1 随实现提供 `scripts/acceptance/product-windows.ps1`，约定参数 -Tarball、-ExpectedSha256、-Stage、-TempRoot。检查每个原生命令的 LASTEXITCODE 和脚本退出码。阶段参数按 WIN1→当前包累计运行，输出 OS、摘要、场景结果和清理报告。脚本未交付或缺机器时按阻塞登记。
- WIN3 起在宿主源码目录执行 `go test ./...` 并增加 Windows 管道、任务和进程集成测试。WIN5 必须复跑全部 Windows 场景和 N4 代理矩阵。升级入口只消费已发布制品。若 WIN4 尚无发起能力，先以 WIN5 隔离测试驱动验证 WIN4→WIN5 的切换原语，并用两个隔离的支持升级的构建验证控制面。正式渠道需要下一可用兼容版本才能证明的部分独立挂账，禁止宣称已完成实际跨版升级。

## 发布门禁

指定单一发版主责，从已合入 main 的确定提交构建唯一最终 tgz。记录文件长度、全件 SHA256、tar 层 SHA256。双端及适用 Windows 环境核对同一原件并提交验收，跨平台独立构建比较 tar 层。产品验收失败不得打 tag。确认 dry-run、tag 提交、公开 Release 状态和资产摘要后，按逐次授权手动触发 publish.yml，传 tag 与 expected_sha256，发布原件。运行 release-probe 核对 registry 记录、integrity、来源证明、制品、隔离安装及净停，Windows 补原生安装核验。状态未知先查证，禁止重复发布。

发生故障先判断是否已经发布。未发布时修复后重新构建并验收变更原件。已发布时保留历史和证据，另排修复 patch。N4、WIN5 验收回执逐条注明已验证、阻塞和后续真实渠道待验证项。

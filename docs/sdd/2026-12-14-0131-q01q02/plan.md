# 0.1.31 块计划 — Q01 双机验收收口 + Q02 数据恢复 + H1/H2 M1 提案收编

> SDD 计划（spec=docs/sdd/2026-12-13-product-quality/plan.md §Q01/Q02 + Mac M1 回执两条加固提案）。
> 主写 vince-pc（单实现线）；darwin 侧 Q01 分域归 Mac（支援角色出证据，本计划 C4）。
> 基点 origin/main=989738c（0.1.30 链闭环后）。

## 范围与判据（spec 摘录）

- **Q01**：验收判据硬化——末行 `PRODUCT-E2E PASS` 为唯一绿判（失败/超时/缺末行均不得判绿）；
  补测「退出码为零但无终态」情形（F04）；清理前核实本轮进程/资源归属（F12）；
  3 托盘+4 挂载+1 引擎能力断言逐项核对；托盘常驻与 Linux 无头行为。
- **Q02**：F01 修复（备份对读 1 行、恢复 0 行）；恢复矩阵=临时库覆盖普通库/已提交未写回
  WAL/陈旧副文件/损坏备份/中途退出；先验证候选副本成功再切换；保留原始备份与失败前数据；
  排除域沿用既有策略（oauth 不入代备份，恢复后重新 device 授权）。
- **H1**（Mac M1 提案①）：secrets 写入面拒收 `${` 形态（IF 模板串非密值，AF 不解析）。
- **H2**（Mac M1 提案②）：provider-update 未知字段 400（现静默 no-op 回 200）。

## 侦察结论（代码事实）

- **F01 机理**（upgrade.py）：`backup_data_root` L126-130 成对拷 `-wal`（未 checkpoint
  已提交帧随快照保留），但 ①manifest 不记 wal 成员 ②`restore_data_root` 只回填
  MANAGED_STORES 主库文件且先 `_drop_sidecars` → 备份 wal 中的已提交帧被静默丢弃。
- **H2 机理**（server.py:4238 `_handle_cloud_provider_update`）：changes 白名单推导
  （L4265-4267）静默忽略未知字段；`key_action` 校验在位（keep|replace|none），客户端
  误用 IF 时代字段名 `replace_key`/`new_key` 得 200 no-op。
- **H1 落点**（config.py:495 `write_secret`）：单写口在位，加形态校验即可全面收口。
- **Q01 落点**：scripts/acceptance/e2e/linux/z1-tray-linux.sh、z2-deploy-linux.sh（无
  终态判据行；清理按进程名/容器名匹配=F12）。

## D 决策

- **D1（F01 修法=restore 补全配对回填）**：备份侧保持字节级镜像哲学不变（损坏库照常
  备份），manifest 增记 `<store>-wal` 成员；restore 主库回填后同代 wal 跟回（先库后
  wal，同代配对自洽）。不改备份契约（否决 checkpoint-at-backup：对活库写入违背备份
  纯度；否决 VACUUM INTO 主路径：损坏库不可用，仅可作后续增强不进本块）。
- **D2（Q02 verify-then-switch）**：restore 重构为 暂存→验证→切换 三相——
  暂存=成员集拷入 `root/.restore-stage-<pid>/`；验证=manifest 对账+在册成员在位+
  暂存 sqlite `PRAGMA quick_check`；切换=暂存件逐文件原子 `os.replace` 落位（含 wal
  配对）。任一验证失败=零目标变更（现行为为逐文件直写，验证前即动目标）。
- **D3（失败前数据保留）**：切换前将目标现行成员集移入 `data/backups/pre-restore-<ts>/`
  （同 fs rename，零拷贝）；成功后保留、**下一次成功 restore 时清理上一代** pre-restore
  （原始 pre-upgrade 备份永不触碰）。中途退出重跑收敛：staging/prev 目录带 pid+ts 標，
  重跑先清理陈旧暂存再重做。
- **D4（H1=拒收非警告）**：`write_secret` 值含 `${` 即 ValueError（fail-closed，同仓
  风格）；错误信息点名形态与修法（明文值或先在 IF 侧展开）。存量值不在读路径追加校验
  （兼容），仅在下次写入时收紧。
- **D5（H2=未知字段 400）**：已知字段集=白名单推导字段+name/expected_config_fingerprint/
  key_action/api_key；未知字段回 `400 {"error":"unknown_field","fields":[...]}`。
  console 前端仅发已知字段（核实后不破坏）。
- **D6（Q01 终态判据）**：新增 `scripts/acceptance/require_terminal.sh` 门（置顶层——
  e2e/common/ 为套件 glob 面，工具件入内会被编排器当套件 source）：
  被测脚本退出 0 **且** 末行恰为 `PRODUCT-E2E PASS` 才绿；超时/缺行/非零一概红。
  z1/z2 末尾仅在全部断言过后 echo 该行；跨平台契约（darwin 脚本同则，C4）。
- **D7（F12 清理归属）**：z 脚本起跑即记录本轮 spawn PID 清单与 `RUN_TOKEN`（容器名
  后缀），清理仅按清单/token；不再按进程名宽匹配。
- **D8（Linux 无头托盘）**：无 DISPLAY/Wayland 时托盘用例标 `SKIP(no-display)` 并在
  终态行前输出跳过原因清单——跳过有原因（spec 判据），静默跳过视为红。

## 任务分解（TDD 序）

| # | 任务 | 测试先行（RED） | 交付 |
| --- | --- | --- | --- |
| T1 | H1 write_secret 形态门 | 值含 `${` → ValueError；正常值/含 `$` 非 `${` 通过 | config.py 校验+调用方 400 面 |
| T2 | H2 provider-update 未知字段门 | `replace_key` 等未知字段 → 400 unknown_field；已知字段集回归 | server.py 白名单校验 |
| T3 | Q02-F01 RED 实证 | 现行 restore 丢 wal 行用例（未 checkpoint 已提交 tx → 备份对读 1 行 → restore 后 0 行） | 失败用例入册 |
| T4 | Q02-F01 修复（D1） | 同用例转 GREEN；旧格式备份（无 manifest/manifest 无 wal 条目）配对回归 | manifest wal 成员+restore 配对回填 |
| T5 | Q02 verify-then-switch（D2/D3） | 损坏备份→验证拒、零变更；中途退出各相→重跑收敛；prev 目录保留与清理 | restore 三相重构+矩阵用例（临时库覆盖/WAL/陈旧副文件/损坏/中退） |
| T6 | Q01 终态门（D6） | 四态用例：0+行=绿、0 无行=红、非零=红、超时=红 | require_terminal.sh |
| T7 | Q01 z 脚本收口（D7/D8） | 清理归属用例（他名进程不动）；无头跳过面 | z1/z2 终态行+PID 清单清理+RUN_TOKEN |
| T8 | 文档+版本 | known-limitations 恢复语义复核；CHANGELOG 0.1.31 条目 | bump+双 CHANGELOG |

## 契约提案（待 Mac 裁决）

- **C1（restore 语义）**：D1-D3 如上——wal 配对回填+三相切换+pre-restore 保留代
  （成功后下一次 restore 清理）。影响面=upgrade/回退路径，darwin 同代码。
- **C2（H2 错误契约）**：`400 {"error":"unknown_field","fields":[...]}`；已知字段集
  如 D5。console 无感（仅发已知字段）。
- **C3（H1 错误契约）**：write_secret 拒收 `${`；admin 写入面映射
  `400 {"error":"invalid_secret_template"}`；错误文案给修法。
- **C4（Q01 分域+终态契约）**：`PRODUCT-E2E PASS` 末行+require_terminal 门为跨平台
  判据；darwin 脚本（shell 变量边界 `${VAR}` 全包、文件权限 stat_mode）由 Mac 侧
  同则收口、独立出证——z1/z2 的 3 托盘+4 挂载+1 引擎断言 Linux 侧本块核对。

## Review Focus（规格蕴含但用例不覆盖的输入面）

1. **恢复时网关在跑**：os.replace 对打开中 sqlite 的行为两端差异——计划核实
   restore 调用点是否均处停机窗（ensureRuntime/upgrade 流），用例钉住。
2. **旧备份代兼容**：0.1.8 代无 manifest、0.1.30 代 manifest 无 wal 条目——restore
   对三代备份各一回归用例。
3. **provider-update 既有调用方**：console `updateCloudProvider` 实发字段集核验
   （防 D5 误伤）。
4. **`${` 误伤面**：真实密钥含 `${` 的概率与逃生口（错误文案明示）——记录接受态。
5. **require_terminal 的管道边界**：被测脚本经 pipe/tee 时末行判定不被缓冲吞
   （0.1.29 教训同族——tail 吞退出码/行）。

## 验收判据

- 双机适用用例通过+跳过有原因+末行 `PRODUCT-E2E PASS`（Q01 spec 判据，本块起机器化）。
- Q02 矩阵全绿（含三代备份兼容+中途退出收敛）。
- 全量门（typecheck+lint+vitest+pytest）绿；CI 四门绿。

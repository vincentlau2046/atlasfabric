# SDD ledger — plan: docs/sdd/2026-12-08-atlasfabric-hardening-followups（无独立 plan 文件，本台账即计划与进度）

- block: hardening-followups（0.1.9 发布门禁 + 终审遗留三件加固）
- owner: vince-pc | base: 85f3c7f（#67 collab v2）→ 已 ff 至 d81cb08（#60 af-mainline 门禁合入）
- 目标版本: 0.1.10（按合入序赋版本；本块先合即 0.1.10）
- 上游依据: 0.1.9 发布链 SDD ledger（docs/sdd/2026-12-07-atlasfabric-0.1.9-config-layering/progress.md）——Mac 终验 FAIL 项（root 0755≠0700）不阻塞裁定 + 存量 runner 声明遗留 + requests.db 0600 残留（Sec#12 观察项）

## 任务与裁决

### Task 1 ① launcher 全新 root 解包链 0700 — complete
- RED: `bin/lib.test.cjs` 新增 `test_ensure_runtime_fresh_root_chain_0700`（umask 022，root 不预建，断言 root/runtime/<rt> 链 0700）——失败 actual 493(0755) expected 448(0700)，原因正确。
- GREEN: `lib.cjs` ensureRuntime `mkdirSync(dest, { recursive: true, mode: 0o700 })`。bin 8/8。
- Ruling: 0700 仅作用 ensureRuntime 新建路径（recursive mkdir 的 mode 不改既有目录）——既有 root 存量不回溯，与 0.1.9 发布门禁根权限裁定一致（选项②，Mac 端归因 launcher mkdir 0755 系 0.1.6 起既有）。
- 成本: 若未来要求既有 root 也收紧，需显式迁移逻辑，届时另立裁决。

### Task 2 ③ requests.db 文件本体 0600 — complete
- RED: `tests/test_requestlog.py` 新增 `RequestLogPermsTest` 2 项——`test_db_0600_and_fresh_parent_0700`、`test_existing_db_self_heals_and_survives_writes`（chmod 0644 模拟存量库→二次打开自愈→record 后仍 0600）——失败 420(0644)≠384(0600)，原因正确。
- GREEN: `requestlog.py` __init__ 尾 `os.chmod(db_path, 0o600)`（幂等自愈）+ 父目录 mkdir `mode=0o700` 兜底（正常流 data/ 已由布局层 0700 建好）。requestlog 3/3。
- Ruling: -wal/-shm 不在加固面内——网关 requests.db 未开 WAL（全仓无 `journal_mode` pragma），默认回滚日志模式下无持久 wal/shm 文件；0.1.8 提及的 `-wal 成对副本` 属升级备份对假想/其他库形态的防御，非本库实际持久物。
- Ruling: upgrade.py / importer.py 的 sqlite staging 副本（60/303/1002 行）同隐私类但始终处于 data/ 0700 目录层防护内，本轮不扩面（目录层已防越权遍历）；记观察，若未来 staging 外移需重新裁决。
- 成本: 若有绕过目录层的备份/同步工具外泄库文件，文件位 0600 是最后一道防线——本轮已补主库；staging 副本暂赖目录层。

### Task 3 ② 网关 runner 环境声明（配置面，TDD 豁免）— complete
- `packages/product/gateway/pyproject.toml`：`requires-python >=3.11`（生产 vendored 3.11 + 双机 dev 3.13 实测带）、`dependencies = []`（纯标准库如实声明）、dev 组 `pytest>=9,<10`（vince-pc 9.1.1 / Mac 9.2.0 实测带）、`testpaths=["tests"]`。
- Ruling: pyproject `version` 硬编码镜像 `atlasfabric_gateway/__init__.py`——PEP 621 要求静态版本；本文件从不参与构建/发布，第三版本源的漂移风险以 chore(release) bump 纪律约束（已同步 bump 三处 0.1.10）。
- 成本: 忘记同步 bump 时 pyproject 版本位滞后——仅影响声明一致性，无运行时影响。
- Ruling: Mac 侧 runner 切换/验证（pip 安装 dev 组）留待 Mac 开工时执行，本侧仅落声明（双机分工：实现面 vince-pc，runner 迁移属 Mac 环境操作）。

### Task 4 版本位与门禁 — complete
- 0.1.10：package.json + gateway `__init__` + pyproject 三处；lockfile `--package-lock-only` 重生成（单行差分核实）；root CHANGELOG [0.1.18]、product CHANGELOG [0.1.10]（候选标记，随发布转正）。
- 门禁：bin `node --test` 8/8；网关 pytest 全套；控制台 vitest + typecheck + lint；af-mainline 三检随 PR。

## 进度

- 2026-12-08 vince-pc: 三件实现完成（RED→GREEN 取证如上），版本位/双 CHANGELOG/lockfile 落定，draft PR #70 已开（认领板：`vince-pc | hardening-followups | d81cb08`）。
- 2026-12-08 vince-pc: 全套门禁——bin 8/8；网关 pytest **580 passed**（3m17s，含新增 RequestLogPermsTest）；控制台 vitest 566 passed + tsc + lint 全绿；release 提交随本行入库，PR 转 ready，合入待用户批准。

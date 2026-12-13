# e2e 平台分层裁决（共性 + 平台差异）

- **裁决**：用户 2026-12-13 定——采纳方案 A（编排器 + 三层套件目录）；备选 B（单体集中 dispatch）与 C（pytest 参数化为主）否决，理由见「备选落选原因」。
- **实施批次**：0.1.27（vince-pc 实施，Mac 评审）。
- **性质**：测试架构修正，不改产品运行时行为。

## 1. 背景与实证（0.1.20–0.1.26 窗口）

单体现在 `scripts/acceptance/product-e2e.sh`（1577 行），平台分叉内联，已造成四类实害：

| # | 实证 | 根因 |
|---|---|---|
| 1 | Mac 端 5 个 darwin-preexisting 失败长期挂账（4 docker + 1 platform 断言） | 环境差异用 SKIP 先例（A09）掩盖，失败无台账归宿 |
| 2 | `test_headless_silent_skip`（s2:51）darwin 挂死、`s1:91` 快速失败（2026-12-13 #116 补评） | Linux 平台语义用例混在通用面，CI(linux) 全绿不可见 |
| 3 | `product-e2e.sh` L527/L1231 uname 门禁、L472/L529 期望值随平台变 | 「共性」步骤内藏平台分叉，双端对账口径漂移 |
| 4 | zsh `===FULL===` equals 扩展吞链、printf 反引号吞词（双端各一次） | 双端 shell 语义差异无隔离面，脚本脆弱 |

## 2. 目标结构

```
scripts/acceptance/product-e2e.sh      # 编排器：探测平台 → 按矩阵选套件 → 台账汇总
scripts/acceptance/e2e/common/*.sh     # 共性套件：双端必须同绿
scripts/acceptance/e2e/darwin/*.sh     # darwin 套件：仅 darwin 跑
scripts/acceptance/e2e/linux/*.sh      # linux 套件：仅 linux 跑
```

### 编排器职责（product-e2e.sh 收敛为）

1. 环境探测：`uname -s` / os-release，归一 `PLATFORM=darwin|linux`
2. 套件选择：`common/*` 全跑；`e2e/<PLATFORM>/*` 全跑；另一平台套件逐文件记 `SKIP(platform)` **进台账**（不再静默）
3. 汇总输出：`PASS n / FAIL n / SKIP(platform) n`，FAIL 明细定位到文件+步骤号；退出码 = FAIL 数
4. 自身零断言：编排器不含任何业务期望值

### common 铁律

- **common 内禁读 `uname`**（lint 钉死：CI grep `uname\|OSL\|Darwin\|darwin` 于 `e2e/common/*.sh` 命中即 fail）
- common 的期望值不得含平台条件（发现即拆去对应平台套件）

## 3. 现有单体迁移清单（1577 行 → 三层）

- **common**（抽取）：协议/状态机、launcher 语义（start/stop/switch/doctor）、CAS profiles/bindings/keys、pools/cloud API、console 资产伺服、request log/metrics/anomalies、响应缓存与限流——L472/L529 类平台条件期望值拆出
- **darwin 套件**：托盘三态/AX 菜单/pbcopy/open、darwin-stub 与 mlx/llama-cpp metal 合成形态、zsh 语义回归（`===` 行首、反引号传递）
- **linux 套件**：步 34 docker 全链（A09 门禁语义原样迁入）、gdbus 骨架、xclip 剪贴板件
- 幂等：既有步骤编号与 pass/fail 文案格式保持，外部对账脚本（双端三对账）不改口径——**common 产物对账，平台产物入各自验收记录**

## 4. pytest 同纪律

- 平台语义用例移 `tests/platform/{darwin,linux}/`（或最少：平台敏感用例强制 `platform` 注入参数，禁止裸读 `sys.platform` 出语义分叉）
- 本轮两处 MINOR（`test_block12_s2_tray_linux.py:51` 挂死、`test_block12_s1_cli_entries.py:91` 快速失败）为本纪律首批归宿
- Mac 侧套件基线重立：darwin-preexisting 5 失败随迁移消账或显式转平台套件

## 5. CI 与门禁

- `test-build`/`product-e2e` 双端跑不变；e2e job 输出标注平台
- 门禁口径：**common 双端全绿 + 各自平台套件全绿**；`SKIP(platform)` 不算绿也不算红，单独列示
- impl-line 门禁不受影响

## 6. 备选落选原因

- **B（单体集中 dispatch + SKIP 台账）**：改动小，但平台语义仍淹在公共文件，评审焦点与对账口径依旧混层
- **C（pytest 参数化为主、e2e 只留 smoke）**：shell 级平台行为（zsh 语义、剪贴板件、AX 菜单）不可达

## 7. 验收标准（0.1.27 批次 RED→GREEN）

1. RED：`e2e/common/*.sh` 中 grep 到 uname/平台条件 → lint fail
2. RED：在 darwin 跑 linux 套件任一文件 → 编排器记 `SKIP(platform)` 且退出码不受其影响
3. GREEN：Mac 本地 `product-e2e.sh` 全量 = common 全绿 + darwin 套件全绿 + linux 全 SKIP(platform)；vince-pc 端对称
4. GREEN：`test_headless_silent_skip` 两处 MINOR 归宿后，Mac pytest 全量 0 挂死 0 平台误报

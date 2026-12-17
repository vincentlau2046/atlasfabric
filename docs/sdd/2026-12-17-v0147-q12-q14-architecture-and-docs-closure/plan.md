# v0.1.47 plan——Q12 server.py 按域拆分 + Q14 文档与限制终审

> **补登注记**：本 plan 于 T4 落盘（2026-12-18）。设计在 T1 开工前会话内完成并
> 按此执行；「plan.md 先行」纪律的落盘滞后如实记入 progress.md 遗留。工作单 39cc
> 三版串行（0.1.45→46→47）第三棒；主线基点 9da3034（v0.1.46 合入）。

## 范围与红线

- **红线 1（Q12）**：server.py 拆分严格 parity-only——禁改状态码/错误体/锁序；
  每次只迁一个模块，立即全量 pytest 验绿再迁下一个。
- **红线 2（预设裁决，用户工作单）**：维持确定性路由内核——时延感知（latency-aware）
  不引入，仅文档记录（本 plan + CHANGELOG 遗留注记 + 排期行即记录位）。
- **红线 3**：不改前端业务功能；不破坏单文件 HTML 与离线安装。

## T1——server.py 三步拆分（parity-only）

Handler 类方法按域迁出为 Mixin（ServerDeps 前缀注入，既有 cloud_handlers/
pools_http 同型；新模块禁反向 import server）：

1. `config_handlers.py`：_handle_put_profiles / _handle_put_bindings /
   _handle_put_keys / _handle_put_config + 模块级 _extract_profile_key_channel /
   _validate_profiles / _validate_bindings / _validate_keys + 键助手三件 +
   _PROFILE_*/_BINDING_* 常量族；
2. `security_handlers.py`：_security_append_key → _handle_import_apply 10 方法
   （键/鉴权/导入应用域）；
3. `engine_handlers.py`：引擎/ packs/部署向导域 10 方法 + _packs_* 模块级族 +
   _validate_engines + 6 助手 + 类属性 _ENGINE_ACTIONS（Handler 类属性原位，
   非 deps）。

每步门禁：全量 pytest 与拆分前等值（1729 passed, 1 skipped）。
附带：config_diff.py 对 server 的反向 import 改指 config_handlers（拆分暴露的
既有违规一并解除）。

## T2——A11/A07/A06/A12 收口

- Vitest 5.x 升级（5.1.2）：jest-dom /vitest 入口模块级 expect.extend 在 5.x
  不粘着（Invalid Chai property）→ 运行时改 /matchers + 测试内显式 extend；
  类型层 vitest 5 Assertion<R,T> 双参与 jest-dom 单参不合并 → 独立 d.ts 正确
  算术声明；npm audit（--registry=registry.npmjs.org，npmmirror 不实现 audit）。
- A07 存量演练测试：临时双根隔离——导入注册/二次应用幂等（status noop）/旧源
  掩蔽后新根可用/回滚还原配置且零触碰 models/。
- baseline 核销：A06/A07/A11/A12 关闭行（migration-baseline.md）。

## T3——Q14 文档与限制终审

- README/AGENTS/docs/architecture 全量同步：消除过时路径与 --tray 陈旧说明；
- known-limitations 1–9 逐条复核；#9 bind-mount denylist 补验证钉
  （tests/test_bind_mount_denylist.py）后收口；九条 sweep 落盘；
- 隔离临时目录（独立 npm prefix/HOME/数据根）按随包文档跑通干净环境首通
  （install→start→status→doctor→healthz/console 探针→stop）与卸载
  （uninstall 后数据根保留核验）。

## T4——台账与发布

排期 0.1.41–0.1.46 已发标注 + 0.1.47 本块；双 CHANGELOG（补录随包账 0.1.44/45/46
缺失行）；bump 四版本位（gateway __init__ / pyproject / product package.json /
package-lock packages/product）；全量门禁（gateway pytest + console vitest/tsc/
build/lint + Playwright e2e 4 视口×双主题 + bin tests + 干净环境演练）→ progress
终版回执 → PR → CI → 合入 tag。

## 验收门禁（全量、红灯即停）

gateway pytest 全量（等值基线 1729 passed, 1 skipped）；console vitest + tsc +
build + **lint**（0.1.45 门禁补遗）；Playwright e2e（128）；bin node:test（28）；
干净环境首通+卸载演练复验。

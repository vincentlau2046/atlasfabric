# SDD ledger — plan: docs/architecture/atlasfabric-0.1.x-completion.md §1.2 块2「WebUI 同步与编辑安全」

设计状态：**草案（审视落盘，实现随 TDD 逐任务推进）**｜裁决日期与范围：2026-12-08，块2 全部（A03/A04/A05/B7）｜保留项：见审视表「保留/延期」列｜必验平台与隔离方式：vince-pc Linux（单测 + 真实打包控制台 e2e）；Mac 独立复核同份合成验收（支援角色）｜回退动作：patch 位回退（0.1.12 制品回退由 0.1.13 修复承载；配置面块1 契约不动）｜负责端：vince-pc（owner），Mac 支援评审。

## 迁前审视（migration-review §1，基线 6c8fa6a = 0.1.11 发布顶点）

边界：同一实例的配置投影在控制台各页的同步与编辑安全；网关仍是生效裁判，浏览器只提交意图。输入 = 块1 版本契约（GET /admin/config/version：instance + revisions + cfg- 令牌 + integrity，no-store 无秘密）；输出 = 各页投影消费端；状态写入者仍只有网关管理 API；外部依赖 = 既有 5s 轮询（RoutingPage/StatusPage）与 TanStack Query；必须保留的失败行为 = CAS 409/400 verdict 语义、编辑快照防旧草稿（块1 T3）。

| 清单 ID | 代码／可复现证据（0.1.11 现状核实） | 本次处置 | 对用户的影响或理由 | 验收证据／重审窗口 |
|---|---|---|---|---|
| A03 模型池写入 | `RoutingPage.tsx:42,47` 两路 5s refetchInterval 直接重取投影；保存走 putConfigCommit（块1 T3）但页面不消费 config_version——另一页保存后本页最多等下一轮询且无法区分「代变了没」 | **纳入 T2**：版本驱动刷新（queryKey 绑代），替换自建定时器 | B 页保存后 A 页 ≤5s 见新代；轮询不再盲目拉正文 | T7 e2e 双页断言 |
| A03（乱序） | mutation 回执与查询响应无代校验——慢响应可覆盖新态（TanStack 对 query 自带乱序保护；手动 mutation 回执自管） | **纳入 T3**：回执绑定代令牌，旧代不应用 | 迟到响应不倒退 UI | 单测 + e2e |
| A04 路由／壳订阅 | `main.tsx` 全局 `refetchOnWindowFocus: false`（K1 裁决）——恢复焦点不追平 | **纳入 T4**：仅版本 query 例外开 focus 重取 + online 事件监听 | 切回标签页即对账，不动全局 K1 | 单测（模拟 visibility） |
| A05 独立控制台 | 各页数据轮询各自为政（RoutingPage 5s×2、StatusPage 5s×2、UsagePage 15s）；ModelsPage 投影轮询形态同类 | **纳入 T1/T2**：App 级单一版本轮询（轻量端点 2s），各页投影由版本驱动；UsagePage 15s（非配置投影）保留 | 统一版本源，轮询可观测、不重复拉正文 | 单测 + e2e |
| B7 编辑安全 | 编辑中远端代变更：现仅保存时 CAS/快照兜底，编辑过程无提示——「有草稿只提示冲突、保留输入、禁止盲目重存」缺 UI 面 | **纳入 T2**：编辑中代变更横幅（不覆盖输入、不自动重存） | 双页编辑冲突可感知 | T7 e2e |
| 云端页过期（§1.2 审视） | `CloudPanel.tsx` 保存/测试结果过期：成功分支不重取；连接测试发起与返回间输入可变 | **纳入 T5**：保存成功即用服务端确认值失效重取；测试结果绑定发起时输入指纹，迟到不放行 | 不离页即见新值；A 的迟到响应不放行 B | 单测 |
| 完整性呈现（块1 T8 文档承诺「界面标出失败域与修复入口」） | version 端点 integrity 字段已出（块1），console 无消费 | **纳入 T4**：设置页域诊断卡（ok/external_*/corrupted + 修复入口指引） | 坏候选可在界面定位与修复 | 单测 + e2e |
| S-4（Mac 评审缓议） | `upstreams.ts:161-162` 非 409/400 分支丢服务端 message/failed_rollback/current | **纳入 T6**：failed 分支透出回执 | 503 半代回执可见可处置 | 单测 |
| 重启重取基线（Mac 评审 §3-3） | 「重启/回滚后按实例+版本重取基线」仅契约文案 | **纳入 T8**：e2e 重启实例 → console 追平（不比较单调数字） | 实例换代不被误判无变化 | T8 e2e |
| A10/A11 测试隔离与 vitest 5 | roadmap 归块6（A09–A11；B8–B11） | **不适用本块**（归块6） | — | 块6 |
| 离线标旧 | 版本 query 失败 = 数据可能过期，现各页无过期标注 | **纳入 T1**：离线/失败 → 「数据可能已过期」标注 + 重连追平 | 离线不冒充新鲜 | 单测 + e2e |

停止条件核查：不改变对外契约（version 端点已定稿）、不触生产数据/冻结路径、可隔离测试（临时 HOME + 回环 stub + 真实打包产物）、回退 = patch 位回退。无阻塞。

## Rulings

- Ruling B2-1（轮询节奏）: 版本轮询单一 App 级 **2s**（roadmap 验收目标「另一标签页 5 秒内显示变更」——若版本轮询 5s 则最坏 5s+fetch 必然破线；轻量端点 no-store 无正文无秘密，2s 成本可忽略）。页面投影在版本变化时立即失效重取（staleTime 0），不维护各自定时器；UsagePage 15s 保留（非配置投影）。代价：版本端点 QPS = 每 tab 0.5/s，本地单实例场景可忽略。
- Ruling B2-2（草稿与刷新分离）: 表单 state 恒本地（useState），缓存刷新永不写表单；「冲突提示」= 编辑会话开启期间检测到代变更 → 横幅「配置已在别处更新」+ 保存仍按块1 快照/CAS 兜底；**绝不自动重存、绝不覆盖输入**。
- Ruling B2-3（乱序守则）: query 层信任 TanStack 内建乱序保护；mutation 回执仅在与「当前已知最新代」同实例且未落后时应用/提示，落后则提示刷新（不静默丢弃——诚实呈现）。
- Ruling B2-4（K1 例外最小化）: 仅 config-version query 开 refetchOnWindowFocus + online 监听；全局默认不变（K1 不翻案）。

## 任务

- [x] T1 同步层基元（d9dd61a；6 测；轮询 2s 声明钉住 B2-1）（useConfigVersion + App 级轮询 + focus/online 对账 + 离线标旧）
- [x] T2 路由页/模型目录版本驱动 + 编辑中代变更横幅（da76c3e；4 测 + 全 console 578 绿；追平实测 ~2s < 5s 预算）
- [x] T3 乱序回执代校验（B2-3；变异验证补 RED 证明：摘守卫 RED/复原 6/6 绿；TDD 顺序偏差已自陈）
- [x] T4 设置页投影统一 + 域完整性诊断卡（0990a4c；卡 3 测 + settings 43 绿）
- [x] T5 云端页过期修复（别名保存即重取 + 测试输入快照守卫；cloud 28 绿；实现要点：useCallback 旧闭包比对恒等——latest-value ref 修正）
- [x] T6 S-4 503 回执透出（failed 分支 message/rollback；3 测含 statusText 兜底钉住）
- [x] T7 e2e：真实打包 0.1.12 制品 + 步骤 29（双编辑者同代竞争/坏候选 integrity 回路/重启重取基线/version 无秘密白名单）；浏览器双页/四视口双主题验收归 Mac（§1.3 分工）
- [x] T8 版本位 0.1.12（三处镜像一致）+ 根 CHANGELOG 0.1.20 + 产品 CHANGELOG 0.1.12；重启重取基线并入步骤 29d

## 证据
（随任务追加）

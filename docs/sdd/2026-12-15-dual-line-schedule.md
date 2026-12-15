# 双线并行排期台账 v2（2026-12-15 用户批准版；评审=altasfabric-review 六发现全采纳）

> 用户裁决记录（2026-12-15）：①D1=server.py 按域拆分基建 PR（占一 patch 位，版本位
> 顺延——评审推荐）；②双线并行机制整体批准（P0 契约文档+门禁改造先行）；③0.1.37
> 路由专项范围照评审建议（可观测升级+N13 视觉软偏好；/v1/responses 归 0.1.38）。
> 本端方案评审链（用户指示）：altasfabric-review（本端席，先审）→ Mac
> fabric-reviewer（跨端终审）→ 双批准才进 TDD 实施。

## P0（并行成立前提——双线实现 PR 开立前必须合入）

| # | 件 | 内容 | 主写 | 自测门 |
|---|---|---|---|---|
| P0-1 | providers 契约文档 PR | providers 记录 schema 全形（anthropic_auth/upstream_face_path/supports_vision·caps/model_specs·floor）+**发现面模型行形状**（pool catalog 候选源消费面）+apply_upstream_auth 单写口边界+responses 原生可服务性**预留字段位**；双方签认 | vince-pc | Mac 签认 |
| P0-2 | impl-lines-gate 路径分域改造+协同文档 v2.1（同 PR） | 全仓单线→路径分域双线（Mac=云端配置链+控制台交互；vince-pc=路由专项+Q08/Q09/Q12）；**相交 fail 且输出交集清单**（人工确认协调点后豁免）；draft 计入不变；四自测案（双线不相交双 PASS/相交 fail 输出清单/draft 计入/豁免不回归）；dual-machine-collaboration.md「单实现 PR」条款同 PR 修 v2.1 | vince-pc | 四案 |
| P0-3 | server.py 按域拆分基建 PR（D1 裁决） | cloud_handlers/pools_http 行为保持抽取（Q12 预支一步）——消掉最大必然交集；占一 patch 位 | vince-pc | 全量回归+行为逐字节 |
| P0-4 | e2e 脚本按域分文件 | product-e2e.sh 交集消解（R2，随 P0-3 同批） | vince-pc | 编排绿 |

**协调点清单（开立前交换 file-touch 预告；交集文件指派写者=先合方写、后合方
rebase-only，写入双方 PR 正文）**：server.py（P0-3 后消失）、product-e2e.sh
（P0-4 后消失）、providers 契约文档（P0-1 单写口）。

## 双线定义与版本/发布纪律（评审 R4/R5 收编）

- **线 A（Mac）**：云端模型配置完整链路升级 → Q05–Q07 → Q10 →（Q11 协作）；
- **线 B（vince-pc）**：路由专项 0.1.37/0.1.38 → Q08 → Q09 → Q12；
- **版本位**：按合入序分配；各线 bump=合入前最后一次 rebase 之后（版本镜像三文件
  +双 CHANGELOG 机械冲突不提前占位）；
- **发布链串行互斥**：对账→tag→publish→三验窗口同时只允许一条链；发版主责=当次
  合入方；发布记录写明回退面（制品级回退不分行——如实记录）；
- **providers 消费红线（R3-②）**：路由线消费 providers 只走既有读口与
  apply_upstream_auth，禁裸 dict 直读——契约测试钉死（Mac schema 升级时路由线
  测试即红，语义竞态可见）；
- **rebase 复验清单**：Mac 合入后含「pool 候选→provider 引用校验」；后合方按新
  head 复验受影响项（现行规则）。

## 完整排期

| 序 | 版本 | 块 | 主写 | 线 | 评审链 |
|---|---|---|---|---|---|
| 在途 | 按合入序 | #149 托盘缺省开启（Linux 复核过） | Mac | — | 已双端 |
| P0 | — | 上表四件（基建，并行前提） | vince-pc | — | altasfabric-review+Mac |
| P1 | 按合入序 | 云端模型配置完整链路升级 | Mac | A | Mac 席+（涉 providers 契约）签认 |
| P1 | 0.1.37 | **路由专项上**：解析解释面+N13 视觉软偏好 | vince-pc | B | altasfabric-review→Mac 席 |
| P2 | 0.1.38 | **路由专项下**：/v1/responses 形直发（独立迁前审视小节；limitations #2 处置升级） | vince-pc | B | 同上 |
| P2 | 按合入序 | Q05–Q07 首次接入/访问保护/自助诊断 | Mac | A | 双端 |
| P3 | 按合入序 | Q08 指标校验（#7 联动裁决新家归此） | vince-pc | B | 双端 |
| P3 | 按合入序 | Q09 配置交互+AF 原生域契约源裁决+floor 重审（owner=Mac 云端线活跃期内不先动 cloud.py） | vince-pc | B | 双端 |
| P4 | 按合入序 | Q10 六页布局 | Mac | A | 双端 |
| P4 | 按合入序 | Q11 性能（#5/#6 重审） | 双端 | 双线 | 双端 |
| P4 | 按合入序 | Q12 架构对齐（raw 生成器/vitest5/A11 尾巴）+**策略扩展独立审视**（时延感知动摇确定性内核——须用户裁决，Q12 治理窗口） | vince-pc | B | 双端 |
| P5 | — | Q14 文档随实现更正+整体验收 | 双端 | — | — |
| 终 | **0.2.0** | V3 四条复核（Q01–Q12 全验收+兼容复查+限制仅存接受态+SOP 稳定两周） | — | — | **用户明示裁决** |

## 挂账与随行件索引

- start 无 tray 提示（Mac #149 观察）：bin/ 域小件，认领板定归属（Mac 邻接）；
- #144 SOP 句（「必须带 --tray」→「不需要时用 --no-tray」）：随 #149 合入由
  vince-pc 改（PR 在 vince-pc 名下）；
- known-limitations 重审窗口：#3→Q09（owner 双线规则）、#5→Q06/Q11、#6→Q11、
  #7→Q08（O5 已收口，评审指名迁家）、#2→0.1.38 路由专项下；
- raw 生成器/AF 原生域契约源：Q12/Q09（0.1.37 可先落路由端点契约 docs，裁决单列）。

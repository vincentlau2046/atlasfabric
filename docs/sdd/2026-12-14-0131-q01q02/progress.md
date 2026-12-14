# SDD ledger — plan: docs/sdd/2026-12-14-0131-q01q02/plan.md（#136，spec=product-quality/plan.md §Q01/Q02 + Mac M1 两提案）

| 任务 | 状态 |
| --- | --- |
| 契约 C1-C4 | **Mac 裁决 2026-12-14：C1/C2/C4 照案批准；C3 批准附强制修正（双写口——cloud.secrets_set 为独立第二口，单门会漏，Mac M1 踩点即此）** |
| T1 H1 双写口拒收 | **已实施（adf9669）**：config.SecretTemplateError（ConfigError+ValueError 双谱）+write_secret/secrets_set 同则；单值面 probe 前 fail-fast 400 invalid_secret_template（cloud add/update 换键），PUT 多值面 CAS 前整批预检（scan_template_secrets）；keys 两面值服务端生成无暴露面（盘点实证）；$ 非 ${ 放行 |
| T2 H2 未知字段 400 | **已实施（adf9669）**：13 键白名单（含 probe_model 盘点核验）；400 {error:unknown_field,fields:[...]} |
| T3 F01 RED | **已实施（f3d67ba）**：备份成对捕 wal、restore 丢帧——0≠1 断言红；注：RED 用例 restore 前全程不开备份对（打开即自愈 checkpoint，红会假绿——既有 test_backup_includes_wal_sidecar 的隐陷阱） |
| T4 F01 修复（D1） | **已实施（dbfd606）**：manifest 增记 <store>-wal；restore 同代回填（后经 T5 细化为验证期 checkpoint 折叠——可观察契约不变）；旧代按文件在位对账；越界/无主库 fail-closed |
| T5 verify-then-switch（D2/D3） | **已实施（da68e0c）**：三相化（暂存→TRUNCATE checkpoint+quick_check→pre-restore 快照+原子切换）；损坏备份拒切零变更；pre-restore 成功清上一代（中断轮下次清）；Mac T5 建议收编（pre-restore 域非受管存储钉住） |
| T6 终态门（D6） | **已实施（91d2732→1a82e6c 挪位）**：require_terminal.sh 六态自测过（含 Mac 建议的 tee/pipe 第五态）；置 scripts/acceptance/ 顶层——**教训：e2e/common/ 为套件 glob 面，工具件入内被编排器当套件 source（本地实测自抓）**；CI product-e2e 步骤经门 |
| T7 清理归属+演练 | **已实施（1a82e6c）**：镜像 tag token 化（trap 不再 rmi 固定 tag）；容器 ID 登记+固定名兜底；28b 改数 pre-upgrade-*（pre-restore 域 D3 另计）；本地全链 e2e PASS 63/FAIL 0/SKIP 3+门 PASS（z0 真 docker 全链） |
| T8 docs+bump | **已实施**：双 CHANGELOG 0.1.31；known-limitations 复核=无恢复语义条目需动；bump 7 文件位（同 0.1.30 形） |
| Q01 darwin 分域 | 待 Mac 同则出证（C4：${VAR} 边界/stat_mode+require_terminal 同则） |
| 联合验收 | 待 Mac 终评（3 托盘/4 挂载/1 引擎断言 Linux 侧本地已核对） |

## 教训入账

- **D3 双谱异常类**：SecretTemplateError 继承 ConfigError+ValueError——两写口管理面既有映射（invalid_secret/ConfigError 面）均可接，专用 400 由调用面精判。
- **probe 先于写口的 fail-fast 序**：update 换键的模板拒收若放写口层，probe（发网）先行——网络成本+误报面；提至解析层。
- **28b 全目录计数断言的脆弱性**：`ls | wc -l` 计数隐含「该目录只有一类域」——域扩展（D3 pre-restore）即碎；改按域前缀计数。
- **e2e 套件 glob 面即 API**：common/ 下任何 .sh 都会被编排器当套件 source——工具件必须置顶层。
- 2026-12-14 0.1.31 链收口：
  - #136 合入（e79aaa6，Mac 终评过：C1-C4 逐条符合+restore checkpoint 折叠细化属实义强化）；darwin 出证（e2e 64/0/3 末行 PASS+require_terminal 门 darwin 同则 GATE PASS+静态审计：stat_mode darwin 安全/bash -n 全绿/未引展开 0 命中）。
  - 双端对账：1c38247 树两端独立重建逐字同 sha256=dd32a23c18af4145dac3170991c85a25fafe0fdc4d8f20ea5a4f3c3494acef33（60,320,864B）——node zlib 确定性四连实证（0.1.28/29/30/31）。
  - tag v0.1.31（e79aaa6，annotated）；Release 传原件（回读 sha 一致）；publish run 49261741935 success（#134 新判据第二链）。
  - 三验全 PASS：①正源在册（integrity+provenance+latest）②正源 tarball 逐字同原件 ③正源装机起服 version=0.1.31/doctor null。
  - 事件备案：tarball 资产窗滞后 ~8min 复现（0.1.30 ~10min/0.1.31 ~8min——publish success 后 metadata 在册、资产端点滞后、自行出账；量级 stable，维持 publish.yml 不动裁决）。
  - Q01 双机验收：Linux 侧 e2e 63/0/3+终态门 PASS；darwin 侧 64/0/3+门 PASS——**3 托盘/4 挂载/1 引擎断言双端核对闭环**；F04（退出 0 无终态）机器化清账；F12（清理归属）token 化清账。
  - 待 Mac 装机/M1 回执后本链完全收口。
- 2026-12-14 0.1.32 链收口（known-limitations 三态处置批，#138）：
  - #138 合入（767ee81，Mac 复核无异议：九处实证位核验+darwin 域⑤⑥⑧一致+④失效成立）；零产品代码，版本位随处置记录推进。
  - 候选重建 sha256=3cc094217219ac4666021496054f1478c73abeaa99d129dd4a410af2a913eedf（60,321,312B）；tag v0.1.32（767ee81）+Release 传原件（回读一致）；publish run 49272799360 success。
  - 三验 3/3 PASS：①在册（integrity+provenance+latest）②tarball 逐字同（本轮无滞后窗即出——资产窗非必然，仍留预案）③装机起服 version=0.1.32/doctor null。
  - V3 出口判据③「known-limitations 仅存接受态」达成基线（8 保留/1 失效）。
  - 排期余量：0.1.33=Q13 发布链韧性（vince-pc）、0.1.34-35=P4、0.1.36=Q14 文档收口、0.2.0=V3 四条复核→用户明示裁决。

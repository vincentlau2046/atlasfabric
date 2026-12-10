# SDD ledger — plan: 块7 O1 httpx+池加固（0.1.18；#92 架构基线 §2.1/§3，用户 2026-12-10 托管）

设计状态：**定稿 v1（2026-12-10；#92 已终审并入 main 6dc88f9，本块按其 §2.1 实施）**｜
版本 0.1.18。

## 工作分解（TDD）

- [ ] S1 **httpx 供应商化**：wheel 白名单树（httpx/httpcore/h11/certifi/idna/anyio/
  sniffio，纯 py3-none-any，逐件 sha256 入 manifest）解包入
  `atlasfabric_gateway/_vendor/<pkg>/`，`__main__` 引导 sys.path（httpx 可导入则
  不注入）；build-product.mjs 审计断言禁 `.so/.dylib/.pyd`（A01 守门）
- [ ] S2 **proxy 传输层换 httpx**：server 持有 httpx.Client（server_close 释放），
  四段超时（connect 回环 2.0/远程 5.0、write 30、read、pool 5）；池路径 read=
  min(remaining,120) pre-commit、committed 后 socket 层 relax 至 max(remaining,300)
  （A-B2 两段语义保真——httpx 无公开 per-stream settimeout，经
  response.extensions[network_stream] 有界私有访问 + 降级路径， pinned wheel 使其
  稳定）；follow_redirects=False；iter_raw 首帧零缓冲；字节透传不变；
  httpx 异常→UpstreamUnreachable phase 分类（A-B3 重试语义不动：connect 阶段才
  可重试）
- [ ] S3 **冷却双指纹 + 阶梯短熔断**：endpoint_fingerprint（engine:/cloud:/profile:）
  与 target_fingerprint（<endpoint_fp>/<物理模型>）双键；404→仅隔离 target（1800s，
  修连坐）；401/403→endpoint 60s；连续 2 次连接失败或 3 次 5xx→15→30→60s 阶梯
  （封顶 60s），恢复走既有 claim_probe 半开单飞
- [ ] S4 **池同端口双入口**：POST /pool/<name>/v1/{chat/completions,messages}（+GET
  /pool/<name>/v1/models）；<name> 归一 fabric-<name>；无视请求体 model 强制进池
  并改写上游目标模型名；requests.db 保留原请求 model + pool_summary
- [ ] S5 **D4 对等模型源**：profiles∘bindings 进 pool catalog/select/forward；
  `<source>/<model>` 显式寻址（local/<m>）；裸名确定性解析（本地就绪引擎 > 显式
  default_route 远程源 > 字典序首启用源）；解除跨源同名禁（保留 fabric- 写禁与
  单源内唯一）；校验器落点点名（server.py 跨域冲突段 + config.py 跨 profile 同名段）
- [ ] S6 **0.1.18 发版**：三镜像 + 双 CHANGELOG + e2e + 发布链

## Rulings

- R-O1-1（httpx 两段超时实现；**F-1 修订 2026-12-10，与实现对齐**）: pre-commit
  read 用 httpx 请求级 timeout（池 min(remaining,120)/直路 120）；post-commit relax
  经 pinned httpcore 1.0.9 通道（request.extensions["timeout"]["read"] 突变 +
  network_stream sock 同步 settimeout）。**降级语义=收紧而非放宽**：任一面拿不到
  → 保请求级超时，committed 后读取受 min(remaining,120) 钳制——即 #42 型截断面
  缺口（实现注释诚实自认，pinned wheel 下不触发）。**wheel 升级门禁 = relax 实效
  回归钉必过**（introspection 断言 0.5→5.0+sock.gettimeout）。
- R-O1-2（透传保真）: httpx Client 关 follow_redirects（3xx 语义不变）；响应
  iter_raw 不解压不改字节；Content-Encoding 头随字节原样透传（与 IF/现 AF 逐字节
  等价）。
- R-O1-3（异常分类映射）: httpx.ConnectError/ConnectTimeout→phase=connect（可重试）；
  写失败→phase=send；读超时/流断→phase=read；其余→phase=read——A-B3 重试集
  （429/502/503+connect）不受影响。

## 评审记录

（待 Mac 评审）

## 收口（2026-12-10）

- S1 ✅ @2f2ace2（vendor 树+manifest+引导+构建审计；隔离态导入验证）
- S2 ✅ @5c63c3e（httpx 传输层；conn-per-request 恢复——keepalive 被 e2e 30d 证伪；
  两段 read relax 经 pinned httpcore 通道；893+10）
- S3 ✅ @70f757f（双指纹+阶梯熔断；908+10）
- S4 ✅ @2db8e25（池双入口；922+10；e2e 步 32）
- S5 ✅ @a345864（D4 对等源+寻址+F-3 两处+记账安全四项；949+10；e2e 步 32a）
- S6 ✅（0.1.18 三镜像+双 CHANGELOG+候选制品
  sha256 9cb59ac840b172cd05ca66fafcbdd8de8d91a4a0f9b0edba1cf562d094f027d8 + e2e PASS）
- R-O1-4：importer 自有引擎×profile 冲突守卫保留（导入面保守于数据面新契约，
  D4 全面统一转后续块裁决）
- S5b ✅ @f9df1b0（自动安全评审 7 项：3 HIGH + 4 MEDIUM——池候选 ingress 共享门/
  快照同代事务/寻址碰撞消歧「先整串字面再寻址+碰撞字面只以限定形发布」/
  default_route 重导入保留/unknown_pool 遥测占位+净化/readiness 单一截止 1.0s/
  导入路由胜者 incumbent 保持+preview 点名；970+10；e2e PASS）
- 候选制品更新：sha256 4f21811762a4c856401c3516cbafc4a29054daad660df717b174927ccba63307
  （替代 9cb59ac8——S5b 后重建）

## 发版收口（0.1.18，2026-12-10）

- 评审：Mac 全片通过（7579296272 @785c249；F-1 台账修订 f930803）+ S5b 增量轻确认
  通过（7585449756 @f9df1b0；自动安全评审 7 项=3 HIGH+4 MEDIUM 全处置）
- 合入：PR #94 → main @ 7fd42bd；验收 tgz 自 main 顶构建
  **sha256 4f21811762a4c856401c3516cbafc4a29054daad660df717b174927ccba63307**
  （与 S5b 候选逐字节同——确定性构建）
- 双端同制品验收：Mac 独立构建全件 sha 逐字节同（tar 层兜底同过）accept
  （jobs/pr94-7fd42bd-artifact-accept + inbox artifact-received 12:37Z）
- tag v0.1.18 @ 7fd42bd → Release（tgz+sha256 资产）→ publish.yml
  （run 48547875067 ✅）→ **三验全过**（integrity=验收原件 sha512 逐字符一致 /
  provenance SLSA v1 / dist-tags.latest=0.1.18；可见性窗短）
- 实测裁决记录：conn-per-request 恢复（keepalive 被 e2e 30d 证伪——上游未读
  请求体即回 429 致服务端脱帧）；Limits 留作并发上限面

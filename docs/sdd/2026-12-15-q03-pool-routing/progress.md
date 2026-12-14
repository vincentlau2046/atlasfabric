# SDD ledger — plan: docs/sdd/2026-12-15-q03-pool-routing/plan.md

基点 main 88a9d39｜分支 feat/q03-pool-routing｜主写 vince-pc｜draft PR #145。

## 评审与裁决

- 2026-12-15 fresh-context subagent 交叉评审：需修订后通过——五必修（OAuth 切号第四站收编/
  anthropic-version 去留钉死/console 面显式裁决/端点枚举 7→8/_PROFILE_KEYS·_BINDING_KEYS
  点名+预设面风险行）全数修订入稿。
- 2026-12-15 Mac fabric-reviewer（#145 回执+inbox）：**批准实施**——三裁决点全按推荐
  （A02-延伸延期 Q09/Q12、N13 裁 a 云面最小实现、#3 保留+契约钉死）；T4b 裁纳入最小实现；
  PoolsPage.tsx 保留不删（P2 岛页面壳）；收编=T1 RED 加 OAuth 切号×bearer 不回写专例、
  anthropic-version 断言须钉桩上游显式收到（防假绿）。

## 任务账

| # | 任务 | 结果 |
| --- | --- | --- |
| T1 | #21 契约①出证（RED） | **完成**：6 红（池/直路/反桥/OAuth 切号/探针/绑定面，bearer-only 桩 401=#21 故障形）+1 缺省兼容钉绿。测试 bug 两起自纠：凭据须走 key_env_var+secrets 通道（record 裸 api_key 非凭据源）；env 名 C3 正则拒连字符。 |
| T2 | 契约①实现（GREEN） | **完成**：cloud.apply_upstream_auth 四站单写口（池/直路/切号薄委托/探针）+anthropic_auth 字段（provider 写面白名单+枚举 fail-closed+投影显式化；binding 面 _BINDING_KEYS+read_effective_upstreams 合并）。修 helper 反桥条件（reverse 恒 anthropic 面，与入站路径无关）。契约 7/7 绿；全量 1592 passed, 1 skipped 零回归。 |
| T3 | #21 契约②形状矩阵 | **完成**：passthrough SSE×bearer 逐字节透传（池/直路双面）+anthropic-version 桩显式收到断言；桥两向既有锚盘点（translate 45+bridge_http 26+reverse 11+anthropic_reverse 36）。9/9 绿。 |
| T4 | N13 媒体回落（裁 a） | **完成**：request_needs_vision（image_url/image 块同判）+RuntimeView.vision_known_no（显式 supports_vision=false 集，caps 缺失不排除=保守缺省）+select_pool vision_unsupported 排除族+实发面接线（dry-run 无请求体=False）。RED 2→GREEN 4。 |
| T4b | console 最小面 | **完成**：CloudWorkbench provider 编辑器 Anthropic 鉴权头下拉（dirty-only 提交）+cloud.ts 类型。RED→GREEN；console 735 passed。 |
| T5 | 六核对面矩阵补例 | **完成**：斜杠 ID 三面（写侧 round-trip/实发逐字/账列含 //dry-run 零副作用）+#7 双零痕迹出证（池 429 账号账本零写+429 请求内动作语义钉——修一处断言错语义：429 不写跨请求冷却，401/403/404 才写）。D4 同名跨源既有锚 12+ 例盘点入矩阵。池数据面 49/49。 |
| T6 | 三持续项文档收口 | **完成**：known-limitations #2 行号修正（611→575）/#3 契约钉死注记（Q09 重审）/#7 出证完成注记（O5 窗口仍开放）；plan 矩阵终表回填。 |
| T7 | Mac 交互与契约评审 | 待 Mac（darwin 同件验收+交互实测+候选顺序/开关/真实用户路径）。 |
| T8 | bump 0.1.35+双 CHANGELOG | 待 T7。 |

## 裁定记录（Ruling）

- T2 Ruling: apply_upstream_auth 反桥条件=「bridge==reverse 或（非桥∧anthropic 入站）」
  而非初稿「anthropic∧(reverse∨非桥)」——反桥上游面恒 anthropic 而入站是 openai，
  anthropic-version 恒发随之。初稿条件使反桥丢失 version 头（T3 测试即抓）。
- T4 Ruling: vision 排除族计入协议兼容面（与 cross_location_disabled 同族）——全排除
  → no_ready_target（503 可重试语义）而非 no_compatible_target（400 结构性）；
  vision 元数据是可变运营态（spec 更新可解），不属结构性不可路由。
- T5 Ruling: 池 429 不写跨请求冷却（动作表 §6.2 请求内动作：等/切；401/403/404 才写）
  ——T5 首版第二例误断言「冷却阻止重试」为错语义，修正为钉现状（无跨请求冷却）。
  该语义同时是 #7 的强化证据（双零痕迹）。

## 平台证据

- Linux（vince-pc）：网关全量 1592 passed, 1 skipped（T2 后）+池族 155+console 735；
- Mac darwin：待 T7 同件验收。

## T7 回执与收尾（2026-12-15）

- Mac T7 darwin 同件验收 **PASS**+交互面实测（API 层）4/4 绿：create 缺省=x-api-key（现行为不变）/update→bearer 200 生效/非枚举 400 fail-closed/探针 grade·auth·http 形态如实。候选 tgz aaabf885…（60,342,172B）；darwin e2e 69/0/3+GATE PASS；新增测试面本地 58/58；console bundle 两枚举下拉预览复核。
- 观察项（Mac，不阻）收编即修：masked_auth 掩码文案感知 scheme（bearer 模式探针掩码不再误写 x-api-key——实发头正确、仅展示文案误导运维）。RED→GREEN（契约 9/9+探针/云域回归 101 绿）。

## 0.1.35 发布链收口（2026-12-15）

- 合入：#145→main 2d7d9d3（四 CI 检查全绿后 merge）。
- 双端对账**确定性八连**：3ac8efd23b9bc16dbe643b8e7822bfc48806926dac703fbaf9ac7425f41eec5a（60,342,714B）。时序分歧勘明：Mac T7 候选 aaabf885… 逐字节复现于掩码修前树 b837519 重建（542B 差=masked_auth 修压缩形变）——非构建不确定；Mac 重建最终树逐字同。
- tag v0.1.35（2d7d9d3，annotated）→ Release 传验收原件（资产字节数 API 核验 60,342,714B）→ publish run 49391386787 success（expected_sha256 门）。
- **三验 3/3**：①元数据在册（version/integrity/latest ✓）②③制品可取+散列一致=npm-pack 旁路（**CDN 直链 404 持续 45min+/87 试——滞后样本序列延至 0.1.35：0.1.30 ~10min/0.1.31 ~8min/0.1.32 即出/0.1.33 60min+/0.1.34 15min+/0.1.35 45min+**；registry API/npm 路径始终可用）④隔离装机起服（start exit 0→marker **0.1.35**→healthz 200+console 200→净停 ok）。
- 探针经验注记：doctor root 走 `--root` 旗标（ATLASFABRIC_HOME 仅 serve 面——误用落缺省根读旧 marker 的现场教训）；fresh-root marker 首启才落=探针④判据 backlog 项再证。
- 遗留：Mac darwin 同件验收随链（回执待）；backlog 三项不变（探针④判据/npm-pack 旁路自动化/CDN 滞后监控——本链三度实证其常态性）。

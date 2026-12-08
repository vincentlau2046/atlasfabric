# SDD ledger — plan: docs/architecture/atlasfabric-0.1.x-completion.md §1.2 块1「配置提交及生效」

- owner: vince-pc；分支 `feat/config-commit-and-effect`；base `b1ed4b0`（origin/main tip at PR open）
- 协同规则: docs/dual-machine-collaboration.md（collab v2）；版本位按合入序分配（预计 0.1.11，PR 内 bump + CHANGELOG）
- 依据: 定稿路线图 §1.2 表格「块1」+ WebUI 审视两条优先修复项 + 分工段第一批 RED
- 边界: 全程临时 HOME、独立 root、合成配置、回环 stub；不碰真机/权重/生产配置；fixture 脱敏（无明文密钥、无真实 provider 组合）

## 任务

- [x] T1 密钥页契约（先修）: SettingsPage 用真实脱敏 GET 形状渲染（`{id, ref, name?, created_at?}`，无 `key`/`key_digest`），不崩溃、只显示安全元数据；新增/吊销/轮换按意图写；既有秘密不回显、不占位回写；设置保存不再把脱敏列表重组为全量 PUT。
  - RED 证据: 6 用例失败于 `TypeError: Cannot read properties of undefined (reading 'length')`（keys.ts:58 maskKey ← SettingsPage.tsx:84），即审计 B5 渲染崩溃在真实形状下的复现（/tmp/af-011-red1.log）；类型层 RED = `tsc --noEmit` 报 `Property 'ref' does not exist on type 'KeyEntry'`（keys.test.ts:30）等 3 错。
  - GREEN 证据: `npx vitest run`（keys + SettingsPage）10/10；全套 console 门禁 58 文件 562 测试全绿、`tsc --noEmit` 0 错、`eslint .` 0 错（/tmp/af-011-green1.log, /tmp/af-011-console-full.log）。
- [ ] T2 多域同代提交: 路由 profile + binding + 凭据一次受校验提交；保留各域 CAS；第二域校验失败或中断 → 零部分写入（无半代），重试不产生重复 ID；旧 API 兼容（单域 PUT 语义不变）。
- [ ] T3 旧草稿不覆盖新端点: 两个编辑者基于同一代竞争，仅一位成功；只改 binding 的后来提交不得用旧草稿 URL 覆盖较新端点（用两个合成端点核对实际收端 stub，不只看 GET JSON）。
- [ ] T4 有效代一致: 管理读与新请求看到同一有效代；保存后首个新请求命中新 stub；旧在途请求不换目标；不透明版本令牌（实例标识 + 变更域，不含秘密）。
- [ ] T5 健康节拍垫片: 可注入时钟/探测器的测试垫片；区分待探测/已验证/探测失败；间隔暂不支持热改时回执标明需重启监视器。
- [ ] T6 域矩阵文档: 各域读写者与热生效/按周期/需重启矩阵落盘（docs/architecture/）。
- [ ] T7 引擎声明语义: 声明-only 变更不成为运行值（需显式重新部署）；stub 期间改声明的卸包冲突语义。
- [ ] T8 外部变更识别: 合法原子替换 + revision 变化可识别；坏候选（内容变 revision 不变/损坏）不发布半代，可诊断。

## 放行证据（未执行的新门禁，全部须在隔离根以合成配置跑通）

1. 两位编辑者基于同一代竞争，仅一位成功；
2. 第二域校验失败或中断无半代；
3. 保存后首个新请求即命中新 stub，旧在途请求不换目标；
4. 合法外部改动可识别，坏候选可诊断。

## 第一批 RED（路线图「分工与首个交付」指定，先记录后实现）

- R1 改路由并轮转测试凭据 → 记录请求实际去哪个 stub、管理面与页面各看到哪一代；
- R2 两页基于旧绑定同时编辑（只改 binding 的场景，不得用两页同时改 profile 的既有 409 用例代替）；
- R3 引擎只改声明未重启 → 记录运行值是否被未重部署的声明改变。

## Rulings

- Ruling T1-a（列表源与类型）: 密钥列表源 = GET /admin/keys 脱敏读（路线图锚定端点），`KeysView` 类型修正为 `{id, ref, name?, created_at?}`；`putKeys`/`maskKey`/`PutVerdict` 从浏览器数据层删除——脱敏列表无法重建原秘密，全量替换 PUT 仍由服务端保留给 CLI/导入等持明文方（旧 API 兼容不受影响）。代价：依赖全量 PUT 的前端定制流程失去入口（本就不可用）。
- Ruling T1-b（意图写端点）: 新增 = POST /admin/security/keys（服务端生成、响应一次性回显 `sk-af-…`）；吊销 = POST /admin/security/keys/revoke（按 id）。前端 dup-id 判断删除（id 服务端生成，重名由服务端 400 透出）；「轮换」= 生成新 + 吊销旧（服务端无独立 rotate 端点；路由凭据与 profile/binding 的同代轮换由 T2 的多域提交承担）。代价：UI 不再支持自选明文值新增（安全换取；持明文方仍可走服务端旧 PUT）。
- Ruling T1-c（试验台）: TryCard 密钥值由使用者显式填入（列表脱敏后无从反取明文；不新增服务端试验端点）。空值提交给行内提示，不发起 /v1 请求。

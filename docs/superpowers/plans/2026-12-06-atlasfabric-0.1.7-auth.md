# AtlasFabric 0.1.7 鉴权兼容补丁 · Mac → vince-pc 交接

状态：**待 vince-pc 接手评审、实施**。这次交接只同步代码基线和方案，没有实现、提交或发布 0.1.7，也没有授权重启或切换运行服务。后续由用户在 vince-pc 发起，vince-pc 单端主写。

## 开工基线（2026-12-06）

- vince-pc AF 开发仓：`/home/vince/projects/atlasfabric`。已从 `9a109bb` 仅快进至 `af690bb12b212303962432c9d1cf107508220f65`；与 Mac 的 `main`、GitHub `origin/main` 一致，工作树干净。`v0.1.6` 指向 `27c46c98d9c6de7195f7613134f1345e99f64b82`（功能 PR #55）；`af690bb` 是交付证据 PR #56，属于更适合开工的主分支基线。
- 已发布产品：`@atlaswork/atlasfabric@0.1.6`。详见 AF `docs/superpowers/plans/2026-12-06-atlasfabric-0.1.6-bridge-import.md:100`；0.1.6 的测试证据不是 0.1.7 的验收证据。Mac `:9200` 已上 0.1.6；本次未升级或重启 vince-pc 已部署实例，未同步数据根、配置、模型或凭据。
- vince-pc 已核实：Linux x86_64，Node `v24.22.1`，npm `11.19.1`，系统 Python `3.14.4`，`/home/vince/.npm-global/bin/claude` 可执行。独立 worktree 不共享根树 `node_modules`。按仓库 `CLAUDE.md` 先 fetch、核对最新 `origin/main` 及同范围 WIP，再从显式 SHA 开自己的 `/tmp` worktree（例如 `fix/017-inbound-api-key`，检查分支和目录是否已占用）；不切换共享 `main`，不动已有验证 worktree。需要 Node 依赖时只在自己的 worktree 安装。
- **范围：仅 AF 仓。** IF 生产锚定 `v7.12.47`，不改 IF、`:8999`、GPU/引擎归属或本机路由；IF #155 已关闭，#166/#167 留用户亲合。不使用未经用户切换确认的 VL 模型。不从 Mac 复制令牌或配置；测试一律使用合成 key、模型、上游。部署和 npm 发布均按实际授权和既有门禁执行。

## 问题、证据和目标

Mac 0.1.6 实测：相同有效 AF key、相同 OpenAI 兼容后端，`POST /v1/messages` 用 `Authorization: Bearer …` 返回合法 Anthropic `message`（文本、`end_turn`、usage）；用 `x-api-key` 单头则返回 `401 {"error":"invalid_api_key"}`。OpenAI 路径带 Bearer 的真实补全也通过。根因是**前门鉴权缺一种传递方式**，不是桥翻译故障。已实测的是普通 upstream 到本地中继及远端云；不等于独立 cloud provider 域、真正多成员模型池或 Claude Code 全功能都验收过。该补丁不改这些域。

`packages/product/gateway/atlasfabric_gateway/server.py:1339` 的 `_handle_inference` 是两条数据面 POST 的共同入口（`INFERENCE_PATHS`）；`:1358` 只提取 Bearer。`:1363–1385` 同一钥匙库、`all`/缺省拒绝失效 key、`off` 跳过拒绝且仍记账；`:1343` 逐请求清空审计名。`:1519–1535` 从目标自己的配置构造**出站**头，这与客户端入站格式分开。既有 `scripts/acceptance/product-e2e.sh:489` 的 24a–24c 共用 Bearer `$AUTH`，没有覆盖 `x-api-key`。

**交接建议：**把同一 AF key 的两种头都支持，保留 Bearer（OpenAI 客户端 / Claude Code 的 `ANTHROPIC_AUTH_TOKEN`）；添加 `x-api-key`（Anthropic SDK / Claude Code 的 `ANTHROPIC_API_KEY`）。之前讨论的是两条推理 POST 公用同一个入口；不加管理面、其他端点、URL 或 body 携 key，不支持 `Authorization: ApiKey`，不改 `translate.py`、路由选择、响应或认证策略。

### 先把头优先级钉成契约（建议，评审后落盘）

| 入站 | 建议在 `all` / 缺省下如何处理 |
|---|---|
| 单独有效 Bearer | 保留现有效果；不改现有 Bearer 解析兼容边界 |
| `Authorization` 缺席，单独有效 `x-api-key` | 同一钥匙库通过；两条已支持的推理 POST 一致 |
| 有效 Bearer 和 `x-api-key` 同时出现（即使不同） | 只选 Bearer；审计记 Bearer 的身份 |
| 提供了 `Authorization`，但格式空/非法，或 Bearer 无效、停用、过期 | `401 invalid_api_key`；不能把另一头当成第二次校验机会。“兜底”只指未发 `Authorization`，不是鉴权失败后再试 |
| 两者均缺失，或只发空、错误、停用、过期的 `x-api-key` | 原有 401 和异常记账，不向上游转发；重复/多值头边界在评审中确定并用例钉住，勿遍历候选找可用 key |

`off` 不因此打开鉴权：照常放行，只用所选头匹配审计身份；无命中为 `null`。校验和审计统一走现有逻辑；不把凭据文本写进响应、异常或日志。出站仍只用**后端自己的 key**：OpenAI/转换桥是 Bearer；原生 Anthropic 或对应 cloud base 是上游 `x-api-key`（现有协议版本头保持不变）。用两个不同的合成 key 断言客户端 key 从不外发。不要用关闭鉴权或修改生产 key 来“修复”兼容性。

## 实施与验收顺序（0.1.7，仅 patch）

- [x] 接手评审：检查版本基线和上述优先级；有冲突先记裁定，勿把这份交接当成已通过独立评审的实现。先在工作分支的计划/PR 描述回填范围、验收和当前阻塞。
- [x] **RED**：复用 `packages/product/gateway/tests/test_bridge_http.py` 的本地桩，写有效 `x-api-key` 在 `/v1/messages` 返回完整 Anthropic 信封的用例（旧版应 401）；补 `/v1/chat/completions` 成功且形状未变。保留已有 Bearer 断言，使用不同合成 key 验证入站与出站隔离。复用 `tests/test_security_http.py` 钉住双头有效时的 Bearer 身份、错误 Bearer 不回退、错误/停用/过期及空值路径、401/异常与 `key_name`、`off` 放行和审计。未知模型 404 可证明鉴权通过，但不能代替消息和补全的 200 端到端断言。
- [x] **GREEN**：最小改动仅提取一个入站候选；重用匹配、安全策略和审计。不要改原生直通、云/池配置或协议转换层。针对上述 RED 和现有 Bearer 回归复测，再跑 gateway 全量、console/workspace 回归及类型检查。网关命令从 `packages/product/gateway` 运行 `python3 -m unittest discover -s tests -v`（记录所用解释器；产品 e2e 使用包内 Python 3.11）；Node 侧在根目录 `npm test`，控制台类型检查在 `packages/console` 用本地 `tsc --noEmit`。保留命令退出码，不用 `| tail` 包住命令。
- [x] **成品门禁**：更新 `packages/product/package.json` 和 `packages/product/CHANGELOG.md` 为 0.1.7；在 `scripts/acceptance/product-e2e.sh` 步骤 24 新增 24d：仅传合成 `x-api-key` 打 `/v1/messages`，断言完整 Anthropic 信封，旧 Bearer 24a/b/c（非流式、流式、native）保留。用 `node scripts/build-product.mjs` 构建，以 `bash scripts/acceptance/product-e2e.sh <完整 tgz 路径>` 对有 `.sha256` 旁车的同一制品跑 Mac / Ubuntu 两端。先核对隔离目录、端口与测试哨兵；用桩不占真实引擎，不触碰生产。记录平台、SHA、断言计数、退出码、清场；长链挂真实终态和失败监视。Mac 暂不方便时，可先完成开发与 Ubuntu 验证，Mac 验收明确标待办，不用 0.1.6 数据或 GitHub CI 代签。
- [x] **集成/发布**：按项目约定 fresh-context 评审，一切经 PR，不直推 main。要发布时确认已获当次授权；合入后的干净 main 先重打（CHANGELOG 入包），双端以最终同一 SHA256 重验，才 tag → Release 附 tgz + `.sha256` → `publish.yml` (`tag` + `expected_sha256`) → registry 元数据、`npm pack` 原件摘要、provenance 三验。workflow 若仅 registry 传播复核超时但 publish 已成功，回查原件，不重复发同版本。生产升级或 IF 接管另行处理。

---

## 接手记录（vince-pc，2026-12-06）

- 状态：本方案由 vince-pc 单端接手实施（用户指示；Mac 暂不可用，**Mac 端验收留待补做**）。范围、头优先级契约与验收清单照上文执行，无范围变更。
- 裁定补充（评审落盘）：
  - 重复/多值头边界 = `Message.get` 首值语义：重复 `x-api-key`（或 `Authorization`）取第一个值，不遍历候选；首值无效即按无效处理（`test_duplicate_x_api_key_first_value_no_iteration` 钉住：首值错 + 次值有效 → 401）。
  - `Authorization` 空串 / 非 `Bearer ` 前缀（含小写 `bearer`）/ 仅 `Bearer` 无值 → 一律按「Authorization 在场且无效」401，不回落（`test_authorization_present_never_falls_back` 覆盖 5 形态 × 两条推理路径）。
  - 空 `x-api-key`（`""`）≡ 缺失 → 401（`test_x_api_key_invalid_401_without_identity`）。
- Ubuntu 证据（vince-pc，worktree `/tmp/atlasfabric-017-auth`，基线 `af690bb`）：
  - RED：4 失败全为功能缺失（401≠404、None≠'x'、401≠200×2），45 项既有+边界钉子用例全绿。
  - GREEN：`python3 -m unittest discover -s tests -v` = **390/390 OK**（381 基线 + 9 新增；解释器 = miniconda Python 3.13.13，非交接所记系统 3.14.4，如实记录）；根目录 `npm test` = 控制台 **538/538** + workspace 8/8（2 skip 按既有惯例）；`tsc --noEmit` = 0 错。
  - 产品 e2e 步骤 24d 证据见 PR 描述回填（构建制品 SHA256 + 退出码 + 清场）。
- ~~阻塞/待办~~ → 已闭环（2026-12-07）：Mac 端验收与发布均已完成，发布链证据全文回填于 [PR #57 评论](https://github.com/vincentlau2046/atlasfabric/pull/57#issuecomment-7469657131)。

## 发布链证据回填（vince-pc，2026-12-07）

- 合入 `1e9a8fd`（merge #57）→ 干净 main 重打 SHA256 `b6b67d99…dfa8` 与验收制品一致（确定性重打复核通过）。
- **双端同一制品 e2e**：Ubuntu x64 25 步全 PASS、exit 0；macOS arm64 收货 SHA 三方一致、25 组全 PASS、exit 0（均含 24d）。
- **跨端构建 SHA 差异归因（实锤）**：两制品解包 `diff -rq` 零差异，差异纯在 gzip 层（node 22/24 内置 zlib）——构建确定性为**单机级**；本方案「同一制品跑 Mac / Ubuntu 两端」的门禁口径（0.1.6 先例）不受影响，后续沿用。
- tag `v0.1.7` → Release 附 tgz + `.sha256` → publish run 47733304135 全绿（SHA 校验 → publish --provenance 原件直发 → registry 退避复核）；首次 dispatch 报备 SHA 手抄错一位，被 fail-closed 拦截于校验步（未 publish），旁车直读重派。
- registry 三验：`latest=0.1.7`、integrity + SLSA provenance/v1 attestations、registry 原件 sha256 与 Release 附件一致。

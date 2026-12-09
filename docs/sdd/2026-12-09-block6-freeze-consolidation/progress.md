# SDD ledger — plan: 块6 前移·0.1.17 冻结夯实（用户 2026-12-09 裁决：5b 推后，先夯实）

设计状态：**定稿 v2（2026-12-09；Mac 评审通过，F-1..F-8 全采纳已落文）**｜
范围：A09/A10/A11 + B 系夯实项 + **冻结基线逐域对标审计**（用户问询转需求：吸收范围内
逐域对标 8c9f490/池 35aeb10，差异三态挂账——等价/有意差异/缺口）｜版本 0.1.17。

## 工作分解（TDD）

- [ ] T1 **冻结基线对标审计（全量）**：逐域语义对照（配置分层/双协议桥/引擎生命周期/
  能力包桥/pools/导入域 + **框架引擎适配器/vllm/sglang/comfyui 包化等原排除项** vs
  冻结 IF 8c9f490+35aeb10），产出三态对标报告入 ledger（等价/有意差异/缺口→补）；
  用户 12-09 裁决：0.2.x 不开 → 原排除项全部回到 0.1.x 对标与实施队列。
  **闭合边界（F-3）**：0.1.17 只闭合「已实现但与冻结基线语义不一致」的缺口（等价性
  回归）；「基线有而 AF 完全没有」的功能域一律外拆 0.1.18+ patch 队列——本条是
  T1 报告的验收判据，不是开工许可证。
  **基线读取约束（F-1）**：8c9f490/35aeb10 只存在于相邻 IF 仓（Mac
  `/Users/Apple/Projects/InferFabric`、vince-pc `/home/vince/inferfabric`），
  AF 仓不可达；读取方式限定**对象级只读**（`git -C <IF仓> cat-file` /
  `git -C <IF仓> show <sha>:<path>`）——**不 checkout、不建 worktree、不跑其测试、
  不进 :8999**（IF 生产树红线）。
- [ ] T2 **A10 测试隔离**（F-5 修正口径）：`src/test-setup.ts` 加全局 afterEach 复位
  （cleanup + restoreAllMocks + useRealTimers）——67 测试文件中 63 个已有自清理
  **不改它们**；3 个无清理纯函数测试（cssIntegrity/poolLogic/previewGate）作抽查；
  连续三轮全链绿门（验收门 = vince-pc 三轮 + PR 回填）
- [ ] T3 **回归前移**：块1–5a 回归矩阵进 CI 常驻（含 5a 边界用例补齐，自 T7 拆入）。
  **前置（F-4，不解决则评估无输入）**：① CI 内先跑 build-product.mjs 产 tgz
  （product-e2e.sh 默认 TGZ 停在 0.1.6 且 ci.yml 的 test-build 不产 tgz，直接调
  e2e 第一步就败）② 实测单次 e2e 时长定预算，再评估入 required checks
- [x] T4 **双端同制品回退演练**（2026-12-09 vince-pc，PASS=17/0）：已发布制品
  npm pack 双版（sha256 与发布记录一致：0.1.16=7adb298f…b400f、
  0.1.15=439b18e2…60c2）→ 双隔离 prefix 安装 → 0.1.16 首建（管理面写入+数据面
  钉）→ **0.1.15 回退**：旧版读 0.1.16 状态目录（revision 同代无重置、profile
  可读）、数据面转发命中（stub 计数 1→2）、管理面 CAS 写递增 → 前滚 0.1.16
  读回 0.1.15 写入（状态双向穿越）；隔离 mktemp 根、显式 @0.1.15（F-8 全守）
- [x] T5 **A09 夯实**（@f015837）：去「相邻 IF」依赖三件套全落：① 快照
  `api-spec/`（IF 契约分支 spec/model-pools-contract 顶点 6e72775 + AF 实装精化
  4 处；**发现**：池族契约分支未并入 IF main、AF 精化只存在于 Mac IF 工作树未提交
  态——T1 审计挂账）② `gen:api` 改读仓内快照，再生与提交版 schema.ts 逐字节一致
  （SCHEMA_IDENTICAL 实证）③ ci.yml api-contract drift check（再生后
  `git diff --exit-code`）
- [x] T6 **A11 依赖审计**（2026-12-09 vince-pc）：生产依赖 **0 漏洞**（console/
  atlasfabric/gateway 三包 `--omit=dev` 全绿；本地镜像无 audit 端点，对官方
  registry 只读复查）。dev 链 **3 条**（vitest ^3.0.0 依赖链：@vitest/mocker
  moderate GHSA-82fw-gwwq-j7x9/GHSA-qxg6-89mg-rqv8 + tinypool critical×2
  GHSA-5gmw-xhrv-c9v3/GHSA-85c8-ppgw-ccpr）：**豁免**——dev-only 不进生产制品，
  RCE gadget 需本地恶意 worker options 注入面；唯一修复 = vitest@5.1.2（breaking），
  0.1.17 不夹带升级——**挂 0.1.18+ 队列（vitest 5 升级专项，带三轮绿门）**
- [ ] T7 **能力包+本地推理文档收口**：就绪三态/不重启/漂移/安装桥语义写入
  config-reference（用户可见面）；5a 边界用例补齐**拆出归 T3**（F-7：文档任务不混
  测试任务，验收标准单一）——核心节已落（@65ffee7）
- [ ] T8 版本位 0.1.17 三镜像 + 双 CHANGELOG + e2e 回归

## Rulings（用户 12-09 追加裁决）

- B6-4（真机排第二）: 0.1.17 夯实块完成后即走真机窗口（第二优先级）；
  **M1：Mac 卡常备有效，Mac 端自行处理**（不再等用户逐次开窗）；
  **L1：仍须 Linux 训练卡协调交卡**（vince-pc 执行 + Mac 复核，流程不变）。
- B6-5（0.2.x 不开 → 范围回收）: 原排除项（ComfyUI/框架引擎适配器/vllm/sglang/
  asr/tts 包化等）**全部回到 0.1.x**——T1 对标审计扩为全量，缺口按域拆入后续
  patch 队列（0.1.18+，逐块评审实施）；12-08「暂不规划 0.2.x」裁决继续成立。
- B6-6（ComfyUI 延期解除）: 12-08 ComfyUI 延期裁决由本条覆盖——按 T1 审计结果
  排入 patch 队列（真机 I1 图像窗口届时另约）。

## Rulings（草案期）

- B6-1：5b 推后挂起（PR #90 关闭保留设计稿；B5-14 平台分化修正持续有效）
- B6-2：~~冻结对标范围=吸收范围内；ComfyUI/vllm 等包化/框架适配器不参与等价宣称~~
  **已被 B6-5/B6-6 取代（2026-12-09 用户裁决；F-2 消矛盾，现行口径以 B6-5 为准）**
- B6-3：对标报告为「活文档」——后续块沿用其框架增量更新

## 评审处置（Mac fabric-main @ origin/main e4987a3，2026-12-09）

F-1..F-4 Important + F-5..F-7 Minor 全采纳，逐条落入 T1/T2/T3/T4/T5/T7 条目与
B6-2 标注；F-8 记账入 T4 执行约束。评审确认的事实基线（已对码）：config-reference
9 节无三态/漂移字样（T7 范围真实）；product-e2e 无 docker/nvidia/sudo 依赖（T3
可行）；packs.read_state 宽容降级 + 配置域 revision/digest CAS（T4 回退面可行）；
package.json:18 硬编码相对 IF 路径（T5 前提真实）。实施期 Mac 盯三条：T1 不越
IF 红线（对象级只读）、T2 按 test-setup 全局复位做、T5 必带 CI 漂移检测。

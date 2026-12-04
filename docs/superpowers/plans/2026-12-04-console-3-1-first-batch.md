# ③-1 控制台首批（新壳 + 4 页）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans（本会话已确立 inline 执行）。步骤用 `- [ ]` 跟踪。

**Goal:** 0.1.2 控制台对齐——新栈导航壳（六区 IA）+ 首批 4 页（状态/模型/请求/路由）+ 配置/用量占位，块级建设中语义。

**Architecture:** 手写 hash 路由（零新依赖，保深链+刷新保态）+ Shell 侧边栏；AF 原生薄 API 客户端层（`api/af/`，复用 `apiFetch`）；页面吸收岛链逻辑模式（CAS verdict、严格结果判定）与 ProductPage 三卡资产；TanStack Query 管服务端状态（K1）。网关零改动（端点全部现成）。

**Tech Stack:** React 19 + Vite 7 + TS + vitest + @tanstack/react-query + @atlaswork/ui-kit（Card/Button/Badge）。

**Spec:** docs/architecture/atlasfabric-0.1.1-product-delivery.md §7 v1.1.4/v1.1.5（控制台形态裁决 + ③-1 范围裁决）。

## Global Constraints

- 未迁能力显式「建设中」，绝不代理旧网关 :8999、不 mock 数据（v1.1.4 裁决）。
- `.47` 六区导航标签为能力对照基准：状态/请求/用量/路由/模型/配置（base.html 实测）。
- dist footer 契约保留：`data-testid="dist-version"` 显示 `__APP_VERSION__`（版本可见）。
- heading 契约保留：「AtlasFabric Console」。
- 单文件构建约束（vite-plugin-singlefile）；零新增 npm 依赖。
- 密钥不回显：keys 列表只显示 id + 掩码（sk-…末4位）。
- CAS 写入不做静默覆盖：409 显式冲突呈现；400 invalid_config 的 issues 透出。
- 块级建设中对齐能力块：引擎生命周期/GPU/运维操作 → 阶段③-2；异常/指标/用量 → 阶段③-3。

## Review Focus

- 哈希路由未知值：`#/no-such` 应落在状态页（默认区），不白屏。
- upstreams 空 `models` 数组 / 上游缺失字段：模型页聚合不得崩（AF 校验保证非空，但防御性渲染）。
- 请求日志为空库：请求页空态文案，不报错。
- 409 冲突后表单不丢用户输入；重新加载后可重试。
- keys 列表掩码：任何路径不渲染完整 key 值。

---

### Task 1: HashRouter

**Files:** Create `src/shell/HashRouter.tsx`、`src/shell/HashRouter.test.tsx`

**Interfaces:** Produces `useHashRoute(): [route: string, navigate: (r: string) => void]`；route = `location.hash` 去掉 `#/` 前缀，空/未知由调用方回退；hashchange 监听同步。

- [ ] 测试先行：初始无 hash → "status"；`navigate("models")` → hash `#/models` 且 route 同步；外部 `location.hash` 变更 → route 跟随。
- [ ] 实现（~30 行）。

### Task 2: AF 原生 API 客户端层

**Files:** Create `src/api/af/status.ts`、`src/api/af/upstreams.ts`、`src/api/af/requests.ts` + `upstreams.test.ts`、`requests.test.ts`

**Interfaces:**
- `fetchGatewayStatus(): Promise<GatewayStatus>`（name/version/started_at/root/upstreams/requests_total）。
- `fetchUpstreamsView(): Promise<UpstreamsView>`（revision + upstreams Record）。
- `putUpstreams(view, expected_revision): Promise<PutVerdict>`——verdict 吸收 model-pools 语义：`{ok:true, revision}` | `{ok:false, kind:"conflict", current_revision}` | `{ok:false, kind:"invalid", issues:string[]}` | `{ok:false, kind:"failed", status, message}`；网络错抛 ApiError 由调用方 catch。
- `fetchRecentRequests(limit): Promise<RequestRow[]>`（ts/route/model/upstream/status/duration_ms/request_bytes/response_bytes/error）。
- `aggregateModels(view): {model, upstream, host}[]`——upstreams → 模型目录投影（去重 across upstreams 保留全部行，标来源）。

- [ ] 测试先行：PUT 200/409/400/500 四分支 + fetchRecentRequests 形状 + aggregateModels 投影。
- [ ] 实现。

### Task 3: Shell + App 重写

**Files:** Create `src/shell/Shell.tsx`、`Shell.test.tsx`、`shell.css`；Rewrite `src/App.tsx`、`App.test.tsx`

**Interfaces:** Shell 渲染侧边栏（六区 nav 按钮 data-testid=`nav-<zone>`，次级区带「建设中」Badge）+ 内容区 + footer。App 按 route 切页；未知 route → status。路由表：status/models/requests/usage/routing/settings + 次级 cloud/security/anomaly/packs/wizard → UnderConstruction。

- [ ] 测试先行：六区渲染 + 点击切换 + dist footer + 未知 hash 落状态页 + 次级区建设中徽标。
- [ ] 实现；删除 ProductPage 挂载（组件文件保留给页面吸收后清理）。

### Task 4: UnderConstruction + StatusPage

**Files:** Create `src/features/page/UnderConstruction.tsx`、`src/features/status/StatusPage.tsx` + `StatusPage.test.tsx`

- [ ] 测试先行：网关状态块渲染（useQuery stub）；引擎生命周期/GPU/运维块 `data-testid="uc-engine"` 等含「建设中」与「阶段③-2」文案；异常/指标块标 ③-3。
- [ ] 实现（吸收 StatusCard）。

### Task 5: ModelsPage

**Files:** Create `src/features/models/ModelsPage.tsx` + test

- [ ] 测试先行：两上游多模型聚合渲染（模型名/来源 upstream/host）；空 upstreams 空态。
- [ ] 实现。

### Task 6: RequestsPage

**Files:** Create `src/features/requests/RequestsPage.tsx` + test

- [ ] 测试先行：行渲染（时间/路由/模型/上游/状态/耗时）；空态文案；刷新按钮重取。
- [ ] 实现。

### Task 7: RoutingPage（CAS 管理闭环）

**Files:** Create `src/features/routing/RoutingPage.tsx` + test；Delete `features/product/UpstreamsCard.tsx`

**Interfaces:** Consumes Task 2 `fetchUpstreamsView`/`putUpstreams`。吸收 UpstreamsCard 读合并-PUT 逻辑 + model-pools verdict 呈现。

- [ ] 测试先行：列表渲染；添加成功后清空+重载；409 → 冲突提示且**表单输入保留**；400 → issues 列表透出；网络错 → failed 消息。
- [ ] 实现。

### Task 8: SettingsPage + UsagePage

**Files:** Create `src/features/settings/SettingsPage.tsx` + test、`src/features/usage/UsagePage.tsx` + test；TryCard 吸收进 SettingsPage

- [ ] 测试先行：连接信息（console_url=origin/api_url）；keys 掩码渲染（完整 key 不出现）；试验台发请求；usage 页「建设中」+ ③-3 标注。
- [ ] 实现。

### Task 9: 全绿 + 构建 + PR

- [ ] `npm test -w @atlaswork/atlasfabric-console` 全绿；`typecheck`；`npm run build -w …` 成功。
- [ ] `python3 -m pytest packages/product/gateway/tests -q`（确认网关侧无回归）+ node `node --test packages/product/bin`。
- [ ] PR → merge（委托流）→ 分支清理。

# 路由池组与云端接入对齐

用户反馈 0.1.67 的路由池组与云端接入采用相似工作方式，页面呈现不一致。

云端接入由目录选择单项详情。此轮让路由池复用云端接入的目录按钮、选中样式、详情容器和窄屏断点。默认打开首个匹配的池，总览深链定位指定池。批量勾选与详情选择分开。启停、排序、调整首选、接入测试和编辑均保留在当前池详情。折叠只作用于当前候选队列。网关、路由策略和写接口维持现有契约。

回归先验证选中一项时只渲染该项详情。再验证独立批量勾选、候选顺序与折叠、筛选、总览跳转、草稿返回保护和四视口双主题。

浏览器检查移除了池页旧卡片内边距覆盖，按网关返回的 Unix 秒渲染健康观测时间，候选列表和模拟路由共用排除原因文案。

Mac 独立终审复现了保存非首池后切回首项，以及轮询过滤期间抽屉关闭把焦点还给另一个池的问题。保存后保留已编辑的池，详情按池隔离焦点恢复，原触发按钮消失时回到目录标题。显式选中的池刷新后也继续使用其折叠偏好。三条均有可复现回归用例。

## 0.1.68 发布收尾（2026-12-27，Mac 发版主责）

- **合并**：PR #247 按用户授权由 Mac 席执行 merge → `28d3cab`（门禁：CI af-mainline / impl-line-gate / product-e2e / test-build 全绿 @`95d1e4f` + `merge-base --is-ancestor` + `check-mainline.sh`；两票 = Mac 交接面 comment-8097444299 + Linux 整体层 comment-8097127443 与 R1 补充复核 comment-8097593551）。
- **候选与对拍**：Mac darwin 重建 @`28d3cab`（comment-8097719558）：full `afedcd0b966f56ed6aba0c8c03f05ce7bc3edbb76ecc8a99a5021cb10b9c0f37` / tar 层 `3f531ee6fd47742cfef28c0fc49de08206c56f2b1ece6c2157564af6bf536c90` / 60,740,384 B / sri `sha512-MGuUtyGVb08DXMk2mYb/FJsgHBVHsTh3x+gAfrA2jVLmc++vEj9HVDT0ZrJEEwytBE9rrLR6Hg6m3lp5npMxrg==`；隔离装机 e2e 全绿。vince-pc 重建四值逐字一致 → 对拍放行。
- **发布**：tag `v0.1.68`（→ `28d3cab`）+ publish.yml run 51975425287 success（vince-pc 侧执行）；注册表四验（Mac）：NPM latest 0.1.68、registry `dist.integrity` 与验收原件 sri 逐字一致（第九连 0.1.60–0.1.68）、Release `isDraft=false`、已发布制品回拉三方案全同。收口回执 comment-8098250552。
- **生产随升**：双端 0.1.67→0.1.68 全验。vince-pc（tray pid 2587447 / port 9200）；Mac（备份 `~/.atlasfabric.bak-before-up0168-20261227`，doctor `runtime_marker_version: 0.1.68`，五核心面 200）。
- **非阻断注**：e2e 脚本 stop 竞态（`nohup start &` 后 `launcher.json` 落盘滞后端口可服务 ~1s，重试即净停；产品代码零缺陷）——下轮 e2e 加 settle 等待；沿带 0.1.67 两注（product CHANGELOG 括注标题、no-afEntry 外部历史 delta=0 STAY 回退边界）。

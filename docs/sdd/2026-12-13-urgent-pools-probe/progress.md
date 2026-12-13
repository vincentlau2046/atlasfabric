# SDD ledger — plan: docs/sdd/2026-12-13-urgent-pools-probe/impl-0.1.29.md（r2 @ e81bcf5）

- 2026-12-13 vince-pc 开工：评审 6320613690 收编稿实施，通宵目标=明早全量落地（用户令）。
- 批序：S(server: F08/④/F07/F06①/F02/F05/F09-server) → C(console: F01/F03/F04/F10/F05-c/F09-c) → P(Playwright 两场景) → E(e2e common 黑盒步②) → R(bump/CHANGELOG/全量回归/PR/发布链)。
- 2026-12-14 00:xx server 批 GREEN（test_0129 31 例）+ cloud/pools 回归 270 绿（1 端口族 flake 复跑绿）。
- 2026-12-14 01:xx console 批 GREEN（typecheck 净+vitest 705/705+build 过）；Playwright 首块 3/3（真网关伺服单文件 dist；专用端口 9175——9185 守护驻留互撞教训入账）；e2e common d0-probe 3 断言；全量 e2e PASS 64/FAIL 0/SKIP 3；bump 0.1.29 四镜像。
- P1 记账：①publish.yml 复核判据 staged 盲区（0.1.28 事件）②playwright webServer 对守护化 start 的驻留面（已用专用端口规避）③full-suite 端口族 flake +1（Errno 98 家族）。
- 2026-12-14（0.1.30 开块）首项：探针 openai 面路径 /v1 镜像补齐（#129 实测后续，Mac 实证路由 200 vs 探针假红）——upstream_face_path 单写口归一四位（列模型/补全 × openai/anthropic）；RED 2→GREEN 4 例、d0-4 黑盒钉、e2e 65/0/3、cloud 面 94 绿。路由桥共用化（Mac 修法③的完全体）挂后续账——桥自带双约定处理+独立测试面，本项不动绿面。

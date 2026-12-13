# SDD ledger — plan: docs/sdd/2026-12-13-urgent-pools-probe/impl-0.1.29.md（r2 @ e81bcf5）

- 2026-12-13 vince-pc 开工：评审 6320613690 收编稿实施，通宵目标=明早全量落地（用户令）。
- 批序：S(server: F08/④/F07/F06①/F02/F05/F09-server) → C(console: F01/F03/F04/F10/F05-c/F09-c) → P(Playwright 两场景) → E(e2e common 黑盒步②) → R(bump/CHANGELOG/全量回归/PR/发布链)。
- 2026-12-14 00:xx server 批 GREEN（test_0129 31 例）+ cloud/pools 回归 270 绿（1 端口族 flake 复跑绿）。
- 2026-12-14 01:xx console 批 GREEN（typecheck 净+vitest 705/705+build 过）；Playwright 首块 3/3（真网关伺服单文件 dist；专用端口 9175——9185 守护驻留互撞教训入账）；e2e common d0-probe 3 断言；全量 e2e PASS 64/FAIL 0/SKIP 3；bump 0.1.29 四镜像。
- P1 记账：①publish.yml 复核判据 staged 盲区（0.1.28 事件）②playwright webServer 对守护化 start 的驻留面（已用专用端口规避）③full-suite 端口族 flake +1（Errno 98 家族）。

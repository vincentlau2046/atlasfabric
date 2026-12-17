# 升级 SOP（npm 包装机 → 停旧 → 起新）

> 依据：0.1.34 Q13 升级演练（d2 三腿）+ Mac M1 真机升级实录（0.1.33→0.1.34）。
> 已知形态与处置均来自实域证据，非设计推测。

## 1. 标准升级序列

1. `npm install --prefix <目标根> @atlaswork/atlasfabric@<新版本>`（或既有装机内
   `atlasfabric.cjs upgrade` 路径）；
2. 停旧实例（`stop`）→ 起新实例（`start`）；
3. `doctor` 核对：`version` = 新版本；`runtime_marker_version` =
   新版本（fresh root 首启前如实报 null——marker 在 start 首启才落，
   见 known-limitations 探针④判据 backlog 项）。

## 2. 已知形态：跨版本升级后首次 stop 被「token 不匹配」拒绝（设计内行为，非缺陷）

**现象**：装新版本后对旧版本运行中实例执行 `stop`，报
「无法核验实例归属（launcher.json 缺失或 token 不匹配，pid <N>）；拒绝停止，
请用 doctor 检查」。

**机制**：stop 前核验运行实例的 launcher.json 归属（token 比对）。跨版本升级
换代后新 launcher 所持 token 与旧实例所持 token 不匹配——保护性拒绝防误杀
他人实例。同版本重装不触发，跨版本必触发。

**处置**（0.1.34 Mac M1 实录，pid 63588）：

1. 用 `doctor` 确认旧实例归属无疑义（本人会话/本机自管实例）；
2. `kill <旧 pid>`；
3. `start` 起新版本实例，`doctor` 核对通过。

**语义**：这是保护性设计的正确行为，不报缺陷；升级 SOP 按上述三步执行。

## 3. 数据面护栏（Q02 交付，0.1.31 起）

- 跨版本升级不动数据根：池/密钥/配置随升级保留（0.1.34 实证：d2 演练
  seed 候选 rev23 随真实升级保留）；
- restore 三相化：暂存→验证（损坏备份拒切零变更）→切换（pre-restore 快照
  失败前数据）；备份含 `<store>-wal` 成对拷贝（F01 修复）。

## 4. 验收演练

- `scripts/acceptance/e2e/common/d2-upgrade-paths.sh`：同版本重装保留 /
  残树自愈 / 跨版本腿（条件自启）；
- 发布链侧：`scripts/acceptance/release-probe.sh` 四态探针（元数据在册→
  制品可取→散列一致→隔离装机）。**0.1.36 Q04 D6 起**：②制品直链超窗自动
  npm-pack 旁路核验（散列仍比对门槛值；PASS 报文记「直链/旁路」形态字样
  ——CDN 直链滞后三例常态 0.1.33/34/35）；④改 start-then-check（装机→
  起服健康就绪→doctor marker==VERSION→净停——fresh-root marker 首启才落，
  单查 doctor 恒 null 的旧判据废止）。

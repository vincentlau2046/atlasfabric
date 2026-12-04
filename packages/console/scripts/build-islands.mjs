// 逐岛构建循环（岛清单单一源；vite.islands.config.ts 按 ISLAND env 取单岛）。
// 新岛：src/islands/<name>.tsx + 此清单加一行。
import { spawnSync } from "node:child_process";

const ISLANDS = ["security", "anomaly", "connect", "packs", "settings", "usage", "requests", "models", "status", "cloud", "routing"];

for (const name of ISLANDS) {
  const r = spawnSync("vite", ["build", "--config", "vite.islands.config.ts"], {
    stdio: "inherit",
    env: { ...process.env, ISLAND: name },
    shell: process.platform === "win32",
  });
  if (r.status !== 0) process.exit(r.status ?? 1);
}

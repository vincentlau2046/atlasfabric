import { useEffect, useState, type JSX } from "react";
import { useHashRoute, DEFAULT_ROUTE } from "./HashRouter";
import { StatusWorkbench } from "../workbenches/StatusWorkbench";
import { PoolsWorkbench } from "../workbenches/PoolsWorkbench";
import { LocalWorkbench } from "../workbenches/LocalWorkbench";
import { CloudWorkbench } from "../workbenches/CloudWorkbench";
import { UsageWorkbench } from "../workbenches/UsageWorkbench";
import { SettingsWorkbench } from "../workbenches/SettingsWorkbench";
import { readStoredTheme, toggleTheme, type ThemeName } from "../theme";
import "./shell.css";

/** S6 六区 IA（O5 设计 §1，R-O5-1）：六个等长四字任务工作台。
 * 旧 src/islands/* 暂留不删（R-O5-2，旧 IF 宿主兼容）——主壳只挂六工作台。 */
const ZONES: { route: string; label: string }[] = [
  { route: "status", label: "网关总览" },
  { route: "pools", label: "模型池控" },
  { route: "local", label: "本地推理" },
  { route: "cloud", label: "云端接入" },
  { route: "usage", label: "用量观测" },
  { route: "settings", label: "系统设置" },
];

const WORKBENCHES: Record<string, () => JSX.Element> = {
  status: () => <StatusWorkbench />,
  pools: () => <PoolsWorkbench />,
  local: () => <LocalWorkbench />,
  cloud: () => <CloudWorkbench />,
  usage: () => <UsageWorkbench />,
  settings: () => <SettingsWorkbench />,
};

/** 旧 Hash 重定向映射（O5 设计 §1 表，逐条 Shell.test 钉死）：
 * models/packs/wizard → local；routing → cloud；requests/anomaly → usage；
 * security → settings。replaceState 语义（不占历史栈，返回键不回旧区）。 */
const REDIRECTS: Record<string, string> = {
  models: "local",
  packs: "local",
  wizard: "local",
  routing: "cloud",
  requests: "usage",
  anomaly: "usage",
  security: "settings",
};

export function Shell() {
  const [route, navigate] = useHashRoute();
  const [theme, setTheme] = useState<ThemeName>(() => readStoredTheme());

  // 旧路由兼容：命中映射即原位替换地址（hashchange 驱动重渲到目标工作台）。
  useEffect(() => {
    const to = REDIRECTS[route];
    if (!to) return;
    window.location.replace(`#/${to}`);
  }, [route]);

  const active = WORKBENCHES[route] ? route : DEFAULT_ROUTE;
  const Workbench = WORKBENCHES[active];

  return (
    <div className="af-shell">
      <aside className="af-shell__side">
        <h1 className="af-shell__brand">AtlasFabric Console</h1>
        <nav className="af-shell__nav" aria-label="主导航">
          {ZONES.map((z) => (
            <button
              key={z.route}
              type="button"
              data-testid={`nav-${z.route}`}
              className={`af-shell__navbtn${active === z.route ? " is-active" : ""}`}
              onClick={() => navigate(z.route)}
            >
              {z.label}
            </button>
          ))}
        </nav>
        <button
          type="button"
          className="af-btn af-shell__theme"
          data-testid="theme-toggle"
          aria-label={theme === "dark" ? "切换到暖瓷白主题" : "切换到暖炭黑主题"}
          onClick={() => setTheme((t) => toggleTheme(t))}
        >
          {theme === "dark" ? "暖瓷白" : "暖炭黑"}
        </button>
        <footer className="af-shell__foot" data-testid="dist-version">
          dist {__APP_VERSION__}
        </footer>
      </aside>
      <main className="af-shell__main">
        <Workbench />
      </main>
    </div>
  );
}

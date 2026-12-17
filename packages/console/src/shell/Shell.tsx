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
 * 主壳只挂六工作台；旧 src/islands/* 已于 0.1.41 随 A04 尾/A10 收口下线
 * （R-O5-2 兼容期结束，IF 宿主岛面收敛——工作单 39cc 裁决）。 */
const ZONES: { route: string; label: string }[] = [
  { route: "status", label: "网关总览" },
  { route: "pools", label: "路由池组" },
  { route: "local", label: "本地推理" },
  { route: "cloud", label: "云端接入" },
  { route: "usage", label: "用量观测" },
  { route: "settings", label: "系统设置" },
];

const icons: Record<string, string> = {
  status: "M2 12h5l3-8 4 16 3-8h5",
  pools: "m2 7 10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5",
  local: "M4 4h16v12H4zM12 16v4m-5 0h10",
  cloud: "M6 18a4 4 0 0 1 0-8 6 6 0 0 1 12-1 4.5 4.5 0 0 1 0 9z",
  usage: "M4 20V10m8 10V4m8 16v-7",
  settings: "M3 7h4m4 0h10M3 17h10m4 0h4M7 5h4v4H7zm6 10h4v4h-4z",
};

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
              aria-current={active === z.route ? "page" : undefined}
              type="button"
              data-testid={`nav-${z.route}`}
              className={`af-shell__navbtn${active === z.route ? " is-active" : ""}`}
              onClick={() => navigate(z.route)}
            >
              <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
                stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round">
                <path d={icons[z.route]} />
              </svg>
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
        <h2 className="page-title">{ZONES.find((z) => z.route === active)?.label}</h2>
        <Workbench />
      </main>
    </div>
  );
}

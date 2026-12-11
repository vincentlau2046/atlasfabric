import type { JSX } from "react";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useHashRoute, DEFAULT_ROUTE } from "./HashRouter";
import { StatusPage } from "../features/status/StatusPage";
import { ModelsPage } from "../features/models/ModelsPage";
import { RequestsPage } from "../features/requests/RequestsPage";
import { UsagePage } from "../features/usage/UsagePage";
import { RoutingPage } from "../features/routing/RoutingPage";
import { PoolsPage } from "../features/pools/PoolsPage";
import { SettingsPage } from "../features/settings/SettingsPage";
import { CloudPanel } from "../features/cloud/CloudPanel";
import { AnomalyPanel } from "../features/anomaly/AnomalyPanel";
import { SecurityPanel } from "../features/security/SecurityPanel";
import { PacksPanel } from "../features/packs/PacksPanel";
import { WizardPanel } from "../features/wizard/WizardPanel";
import { fetchGatewayStatus } from "../api/af/status";
import { readStoredTheme, toggleTheme, type ThemeName } from "../theme";
import "./shell.css";

/** 六区 IA（③-1 裁决）：标签对齐 .47 dashboard 能力对照基准
 * （状态/请求/用量/路由/模型/配置），次级区显式「建设中」。 */
const PRIMARY: { route: string; label: string }[] = [
  { route: "status", label: "状态" },
  { route: "models", label: "模型" },
  { route: "requests", label: "请求" },
  { route: "usage", label: "用量" },
  { route: "routing", label: "路由" },
  { route: "pools", label: "模型池" },
  { route: "settings", label: "配置" },
];

const SECONDARY: { route: string; label: string }[] = [
  { route: "cloud", label: "云端" },
  { route: "security", label: "安全" },
  { route: "anomaly", label: "异常" },
  { route: "packs", label: "能力包" },
  { route: "wizard", label: "向导" },
];

const PAGES: Record<string, () => JSX.Element> = {
  status: () => <StatusPage />,
  models: () => <ModelsPage />,
  requests: () => <RequestsPage />,
  usage: () => <UsagePage />,
  routing: () => <RoutingPage />,
  pools: () => <PoolsPage />,
  settings: () => <SettingsPage />,
  cloud: () => <CloudPage />,
  security: () => <SecurityPanel />,
  anomaly: () => <AnomalyPanel />,
  packs: () => <PacksPage />,
  wizard: () => <WizardPage />,
};

/** 能力门控（0.1.9 C）：engine_domain=false → 能力包/装机向导折叠为
 * 「本机未启用」，不挂面板不渲染空壳；capabilities 缺失（旧网关形）维持现状。
 * 与状态页共享 ["af-status"] 查询缓存。 */
function useEngineDomain(): boolean | null {
  const { data: status } = useQuery({
    queryKey: ["af-status"],
    queryFn: fetchGatewayStatus,
    refetchInterval: 5000,
  });
  const caps = status?.capabilities;
  return caps ? caps.engine_domain : null;
}

/** AF 壳挂载适配：壳按路由按需渲染（挂载即活动）；activeSeq 恒 0（重挂载即重取）。 */
function CloudPage() {
  return <CloudPanel active activeSeq={0} />;
}

/** 能力包同款适配；onOpenWizard → 向导路由（深链闭环 packs→wizard→packs，W4）。 */
function PacksPage() {
  const engineDomain = useEngineDomain();
  const [, navigate] = useHashRoute();
  if (engineDomain === false) {
    return (
      <div className="af-product">
        <p className="af-product__muted" data-testid="packs-offline">
          本机未启用——引擎域未启用，能力包面板折叠。
        </p>
      </div>
    );
  }
  return <PacksPanel active activeSeq={0} onOpenWizard={() => navigate("wizard")} />;
}

/** 向导路由页：Card 自带「关闭」钮 + Esc → 回能力包（相关面延续，W4）。 */
function WizardPage() {
  const engineDomain = useEngineDomain();
  const [, navigate] = useHashRoute();
  if (engineDomain === false) {
    return (
      <div className="af-product">
        <p className="af-product__muted" data-testid="wizard-offline">
          本机未启用——引擎域未启用，装机向导折叠。
        </p>
      </div>
    );
  }
  return <WizardPanel onClose={() => navigate("packs")}
    onGoCatalog={() => navigate("packs")} />;
}

export function Shell() {
  const [route, navigate] = useHashRoute();
  const [theme, setTheme] = useState<ThemeName>(() => readStoredTheme());
  const active = PAGES[route] ? route : DEFAULT_ROUTE;
  const Page = PAGES[active];

  return (
    <div className="af-shell">
      <aside className="af-shell__side">
        <h1 className="af-shell__brand">AtlasFabric Console</h1>
        <nav className="af-shell__nav" aria-label="主导航">
          {PRIMARY.map((z) => (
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
          <div className="af-shell__navsep" aria-hidden="true" />
          {SECONDARY.map((z) => (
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
        <Page />
      </main>
    </div>
  );
}

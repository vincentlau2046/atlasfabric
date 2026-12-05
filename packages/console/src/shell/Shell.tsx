import type { JSX } from "react";
import { Badge } from "@atlaswork/ui-kit";
import { UnderConstruction } from "./UnderConstruction";
import { useHashRoute, DEFAULT_ROUTE } from "./HashRouter";
import { StatusPage } from "../features/status/StatusPage";
import { ModelsPage } from "../features/models/ModelsPage";
import { RequestsPage } from "../features/requests/RequestsPage";
import { UsagePage } from "../features/usage/UsagePage";
import { RoutingPage } from "../features/routing/RoutingPage";
import { SettingsPage } from "../features/settings/SettingsPage";
import { CloudPanel } from "../features/cloud/CloudPanel";
import { AnomalyPanel } from "../features/anomaly/AnomalyPanel";
import { SecurityPanel } from "../features/security/SecurityPanel";
import { PacksPanel } from "../features/packs/PacksPanel";
import "./shell.css";

/** 六区 IA（③-1 裁决）：标签对齐 .47 dashboard 能力对照基准
 * （状态/请求/用量/路由/模型/配置），次级区显式「建设中」。 */
const PRIMARY: { route: string; label: string }[] = [
  { route: "status", label: "状态" },
  { route: "models", label: "模型" },
  { route: "requests", label: "请求" },
  { route: "usage", label: "用量" },
  { route: "routing", label: "路由" },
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
  settings: () => <SettingsPage />,
  cloud: () => <CloudPage />,
  security: () => <SecurityPanel />,
  anomaly: () => <AnomalyPanel />,
  packs: () => <PacksPage />,
  wizard: () => <UnderConstruction title="向导" stage="阶段③ 完整能力迁移后期" />,
};

/** AF 壳挂载适配：壳按路由按需渲染（挂载即活动）；activeSeq 恒 0（重挂载即重取）。 */
function CloudPage() {
  return <CloudPanel active activeSeq={0} />;
}

/** 能力包同款适配；onOpenWizard 待 P4 向导路由成页后接入。 */
function PacksPage() {
  return <PacksPanel active activeSeq={0} />;
}

export function Shell() {
  const [route, navigate] = useHashRoute();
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
              {z.label} <Badge tone="neutral">建设中</Badge>
            </button>
          ))}
        </nav>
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

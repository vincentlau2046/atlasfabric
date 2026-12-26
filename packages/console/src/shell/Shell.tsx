import { useEffect, useRef, useState, useSyncExternalStore, type JSX } from "react";
import { useHashRoute, DEFAULT_ROUTE } from "./HashRouter";
import { clearRoute, dirtyVersion, isRouteDirty, subscribeDirty } from "../lib/dirtyForm";
import { currentNavIdx, tagNewHistoryEntry } from "./entryState";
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
const NAV_GROUPS = [
  { label: "运行监控", items: [
    { route: "status", label: "网关总览" },
    { route: "pools", label: "路由池组" },
    { route: "usage", label: "用量观测" },
  ] },
  { label: "模型资源", items: [
    { route: "local", label: "本地推理" },
    { route: "cloud", label: "云端接入" },
  ] },
  { label: "管理", items: [{ route: "settings", label: "系统设置" }] },
];
const ZONES = NAV_GROUPS.flatMap(({ items }) => items);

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

  // W3（§4 评审口径②）：已确认渲染路由与地址 hash 解耦——active/标题/
  // aria-current/<Workbench/> 全由 displayed 派生（防「高亮目标页而正文旧页」
  // 分裂）；脏表单在场时地址可先行而渲染不切（草稿保活）。
  const [displayed, setDisplayed] = useState<string>(() =>
    WORKBENCHES[route] ? route : DEFAULT_ROUTE);
  // A3（实现评审简化模型）：pending 记录来源与撤销 delta——
  // soft=地址未动（nav 钮/站内深链被预拦截）：留=清 pending；离=navigate(to)。
  // moved=Back/Forward 已触发（地址在目标项）：留=history.go(delta) 回原项；
  // 离=直接切 displayed（地址已在目标项，零 push——不污染历史栈）。
  const [pending, setPending] = useState<{ to: string; source: "soft" | "moved"; delta: number } | null>(null);
  const leaveDialog = useRef<HTMLDialogElement>(null);
  const displayedRef = useRef(displayed);
  useEffect(() => {
    const dialog = leaveDialog.current;
    if (pending && dialog && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.open = true;
    }
  }, [pending]);
  displayedRef.current = displayed;
  const lastNavIdxRef = useRef<number>(currentNavIdx());
  const dirtyV = useSyncExternalStore(subscribeDirty, dirtyVersion, dirtyVersion);

  // 应用首项打标（幂等）：navIdx 对所有路由项可用（A3 delta 判算基础）。
  useEffect(() => { tagNewHistoryEntry(); lastNavIdxRef.current = currentNavIdx(); }, []);

  // P5a（评审推荐 a）：dirty-only beforeunload——reload/关页走浏览器原生确认
  //（取消=留在原页草稿不丢；放行=刷新，:42 reload 语义不变）。
  useEffect(() => {
    if (!isRouteDirty(displayed)) return;
    const onUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onUnload);
    return () => window.removeEventListener("beforeunload", onUnload);
  }, [displayed, dirtyV]);

  // 路由到达闸门（hashchange 异步到——含浏览器 Back/Forward/深链/手动改 hash）：
  // 干净=直接切渲染；脏=不切渲染（草稿保活），地址**暂留目标项**不撤销
  //（A3 简化模型——撤销只发生在用户点「留在此页」：history.go(delta) 回原项）。
  useEffect(() => {
    const target = WORKBENCHES[route] ? route : DEFAULT_ROUTE;
    if (target === displayedRef.current) {
      setPending(null);
      lastNavIdxRef.current = currentNavIdx();
      return;
    }
    if (!isRouteDirty(displayedRef.current)) {
      setPending(null);
      setDisplayed(target);
      lastNavIdxRef.current = currentNavIdx();
      return;
    }
    const cur = currentNavIdx();
    setPending({ to: target, source: "moved",
      delta: (lastNavIdxRef.current !== -1 && cur !== -1) ? lastNavIdxRef.current - cur : 0 });
  }, [route]);

  // 站内深链 <a href="#/..."> 预拦截（A3：未拦截时 hash 已写、seq=-1 不撤销
  // →「留在此页」URL 与正文分裂）：脏表单时 preventDefault 走 soft 守卫。
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      const a = (e.target as HTMLElement | null)?.closest?.("a[href^='#/']");
      if (!a) return;
      const routePart = (a.getAttribute("href") ?? "").slice(2).split("?")[0];
      const to = WORKBENCHES[routePart] ? routePart : null;
      if (!to || to === displayedRef.current) return;
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
      if (a.getAttribute("target") && a.getAttribute("target") !== "_self") return;
      e.preventDefault();
      if (!isRouteDirty(displayedRef.current)) {
        window.location.hash = a.getAttribute("href") ?? "";
        tagNewHistoryEntry();
        return;
      }
      // Keep the original location until the user confirms leaving.
      setPending({ to, source: "soft", delta: 0 });
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [dirtyV]);

  // 旧路由兼容：命中映射即原位替换地址——不得绕过离开守卫（口径②）。
  useEffect(() => {
    const to = REDIRECTS[route];
    if (!to) return;
    if (to === displayedRef.current) return;
    if (isRouteDirty(displayedRef.current)) {
      setPending({ to, source: "soft", delta: 0 });
      return;
    }
    window.location.replace(`#/${to}`);
  }, [route]);

  // 六 nav 守卫包裹：脏表单时**写 hash 前拦截**（取消=零地址操作只清 pending）。
  const guardedNavigate = (to: string) => {
    if (to === displayedRef.current) { navigate(to); return; }
    if (isRouteDirty(displayedRef.current)) {
      setPending({ to, source: "soft", delta: 0 });
      return;
    }
    navigate(to);
  };

  const leaveConfirmed = () => {
    if (!pending) return;
    clearRoute(displayedRef.current);   // 用户确认弃稿（实例卸载 cleanup 随后成无操作）
    const to = pending.to;
    if (pending.source === "moved") {
      // 地址已在目标项：直接切渲染（零 push——不产生垃圾历史项）
      setPending(null);
      setDisplayed(to);
      lastNavIdxRef.current = currentNavIdx();
      return;
    }
    setPending(null);
    navigate(to);                                   // soft：地址未动，正常 push
  };

  const stay = () => {
    if (!pending) return;
    if (pending.source === "moved" && pending.delta !== 0) history.go(pending.delta);
    setPending(null);
  };

  const active = displayed;
  const Workbench = WORKBENCHES[active];

  return (
    <div className="af-shell">
      <aside className="af-shell__side">
        <div className="af-shell__identity">
          <svg data-testid="atlasfabric-logo" aria-hidden="true" viewBox="0 0 32 32" className="af-shell__logo">
            <rect width="32" height="32" rx="7" />
            <path d="M9 23 16 9l7 14h-4l-3-6.5L13 23z" />
          </svg>
          <div className="af-shell__wordmark">
            <h1 className="af-shell__brand">AtlasFabric</h1>
            <span>@AtlasWork</span>
          </div>
        </div>
        <nav className="af-shell__nav" aria-label="主导航">
          {NAV_GROUPS.map(({ label, items }) => (
            <div className="af-shell__group" key={label} role="group" aria-label={label}>
              <span className="af-shell__group-label" aria-hidden="true">{label}</span>
              {items.map((z) => (
                <button
                  key={z.route}
                  aria-current={active === z.route ? "page" : undefined}
                  type="button"
                  data-testid={`nav-${z.route}`}
                  className={`af-shell__navbtn${active === z.route ? " is-active" : ""}`}
                  onClick={() => guardedNavigate(z.route)}
                >
                  <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
                    stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round">
                    <path d={icons[z.route]} />
                  </svg>
                  {z.label}
                </button>
              ))}
            </div>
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
        {pending && (
          <dialog ref={leaveDialog} className="af-leave-dialog" role="alertdialog" aria-label="未保存更改"
            data-testid="shell-leave-guard" onCancel={(event) => { event.preventDefault(); stay(); }}>
            <h3>有未保存的更改</h3>
            <p>离开此页会丢弃当前草稿。仍在核验的操作会继续核对结果。</p>
            <div className="af-conn__row">
              <button type="button" className="af-btn" data-testid="shell-leave-stay" onClick={stay}>留在此页</button>
              <button type="button" className="af-btn af-btn--danger" data-testid="shell-leave-go"
                onClick={leaveConfirmed}>离开</button>
            </div>
          </dialog>
        )}
        <Workbench />
      </main>
    </div>
  );
}

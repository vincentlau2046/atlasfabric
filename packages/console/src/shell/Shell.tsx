import { useEffect, useRef, useState, useSyncExternalStore, type JSX } from "react";
import { useHashRoute, DEFAULT_ROUTE } from "./HashRouter";
import { dirtyVersion, isRouteDirty, setRouteDirty, subscribeDirty } from "../lib/dirtyForm";
import { tagNewHistoryEntry } from "./entryState";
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

/** W3（§4 离开守卫）：从 history.state.afEntry 读 seq（navigate 打标，单调
 *  递增）——Back/Forward 方向判定用；未打标项=-1（应用首项/外部项）。 */
function entrySeqOf(): number {
  const st = window.history.state as Record<string, unknown> | null;
  const id = typeof st?.afEntry === "string" ? (st.afEntry as string) : "";
  const m = /^e(\d+)$/.exec(id);
  return m ? Number(m[1]) : -1;
}

export function Shell() {
  const [route, navigate] = useHashRoute();
  const [theme, setTheme] = useState<ThemeName>(() => readStoredTheme());

  // W3（§4 评审口径②）：已确认渲染路由与地址 hash 解耦——active/标题/
  // aria-current/<Workbench/> 全由 displayed 派生（防「高亮目标页而正文旧页」
  // 分裂）；脏表单在场时地址可先行而渲染不切（草稿保活）。
  const [displayed, setDisplayed] = useState<string>(() =>
    WORKBENCHES[route] ? route : DEFAULT_ROUTE);
  const [pendingTarget, setPendingTarget] = useState<string | null>(null);
  const displayedRef = useRef(displayed);
  displayedRef.current = displayed;
  const lastSeqRef = useRef<number>(entrySeqOf());
  const revertingRef = useRef(false);   // 自撤销（forward/back 归位）中——复入不清洁 pending
  const dirtyV = useSyncExternalStore(subscribeDirty, dirtyVersion, dirtyVersion);

  // 应用首项打标（幂等——已有标不覆盖）：Back 回首项时 seq 判向才可用
  //（否则 Back 到未打标首项时 seq=-1 撤销分支被跳过，地址停在目标项）。
  useEffect(() => { tagNewHistoryEntry(); }, []);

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
  // 干净=直接切渲染；脏=不切渲染只记 pendingTarget，并按 seq 差撤销地址
  //（Back→forward()，Forward→back()——评审口径①：禁 replaceState 改写历史栈）。
  useEffect(() => {
    const target = WORKBENCHES[route] ? route : DEFAULT_ROUTE;
    if (target === displayedRef.current) {
      if (revertingRef.current) {
        revertingRef.current = false;       // 自撤销归位：守卫保留（用户仍须裁决）
        lastSeqRef.current = entrySeqOf();
        return;
      }
      setPendingTarget(null);
      lastSeqRef.current = entrySeqOf();
      return;
    }
    if (!isRouteDirty(displayedRef.current)) {
      setPendingTarget(null);
      setDisplayed(target);
      lastSeqRef.current = entrySeqOf();
      return;
    }
    setPendingTarget(target);
    const seq = entrySeqOf();
    if (seq !== -1 && lastSeqRef.current !== -1 && seq !== lastSeqRef.current) {
      revertingRef.current = true;
      if (seq < lastSeqRef.current) history.forward();    // Back 已发生→退回原项
      else history.back();                                 // Forward 已发生→回原项
      return;                                              // 归位复入保留守卫
    }
    // seq 不可判（未打标）——保留确认条由用户裁决（地址已在目标项）
  }, [route]);

  // 旧路由兼容：命中映射即原位替换地址——不得绕过离开守卫（口径②）。
  useEffect(() => {
    const to = REDIRECTS[route];
    if (!to) return;
    if (to === displayedRef.current) return;
    if (isRouteDirty(displayedRef.current)) { setPendingTarget(to); return; }
    window.location.replace(`#/${to}`);
  }, [route]);

  // 六 nav 守卫包裹：脏表单时**写 hash 前拦截**（取消=零地址操作只清 pending）。
  const guardedNavigate = (to: string) => {
    if (to === displayedRef.current) { navigate(to); return; }
    if (isRouteDirty(displayedRef.current)) { setPendingTarget(to); return; }
    navigate(to);
  };

  const leaveConfirmed = () => {
    const to = pendingTarget;
    if (!to) return;
    setPendingTarget(null);
    setRouteDirty(displayedRef.current, false);   // 用户确认弃稿（草稿随卸载丢弃）
    setDisplayed(to);
    lastSeqRef.current = entrySeqOf();
    if (route !== to) navigate(to);               // nav 源：地址还没走（hashchange 复入幂等）
  };

  const active = displayed;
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
              onClick={() => guardedNavigate(z.route)}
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
        {pendingTarget && (
          <div className="af-conn__row" role="alertdialog" aria-label="未保存更改"
            data-testid="shell-leave-guard">
            <span className="af-product__warn">
              有未保存更改（含结果待核验未决——后台只核对不重发写请求）：离开将丢弃当前非敏感草稿。
            </span>
            <button type="button" className="af-btn" data-testid="shell-leave-stay"
              onClick={() => setPendingTarget(null)}>留在此页</button>
            <button type="button" className="af-btn af-btn--danger" data-testid="shell-leave-go"
              onClick={leaveConfirmed}>离开</button>
          </div>
        )}
        <Workbench />
      </main>
    </div>
  );
}

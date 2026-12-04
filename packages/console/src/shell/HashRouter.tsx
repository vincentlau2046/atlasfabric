import { useCallback, useEffect, useState } from "react";

/** 手写 hash 路由（③-1 零新依赖）：`#/models` → "models"；无 hash →
 * "status"（六区缺省）。深链 + 刷新保态由 location.hash 天然承载；
 * hashchange 覆盖浏览器前进/后退与手动改址。 */
export const DEFAULT_ROUTE = "status";

function currentRoute(): string {
  const h = window.location.hash;
  return h.startsWith("#/") ? h.slice(2) : DEFAULT_ROUTE;
}

export function useHashRoute(): [string, (route: string) => void] {
  const [route, setRoute] = useState(currentRoute);

  useEffect(() => {
    const onChange = () => setRoute(currentRoute());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);

  const navigate = useCallback((next: string) => {
    window.location.hash = `#/${next}`;
  }, []);

  return [route, navigate];
}

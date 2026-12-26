import { useCallback, useEffect, useState } from "react";
import { tagNewHistoryEntry } from "./entryState";

/** 手写 hash 路由（③-1 零新依赖）：`#/models` → "models"；无 hash →
 * "status"（六区缺省）。深链 + 刷新保态由 location.hash 天然承载；
 * hashchange 覆盖浏览器前进/后退与手动改址。
 *
 * W1 · T-21（FR-21，0.1.60）参数化：hash 形 `#/route?key=value`——path 与
 * params 拆分解析（旧实现整段 slice(2) 作 route，问号即炸 Shell 查找）；
 * 保留 useHashRoute 二元返回与既有调用方式；新增独立筛选读写入口
 * useHashQuery（读=URLSearchParams；写=patch 合并进当前 hash，route 保持，
 * undefined 删键）。同路径仅参数变化也刷新筛选（hashchange 派生，不只观察
 * route）。**URL 筛选契约**：仅非敏感枚举筛选入 URL；密码、查询原文和草稿
 * 禁止写入 URL（FR-21，写入侧由各筛选 hook 自律，路由层不做白名单）。 */
export const DEFAULT_ROUTE = "status";

export interface HashLocation {
  route: string;
  query: URLSearchParams;
}

function splitHash(): HashLocation {
  const h = window.location.hash;
  const raw = h.startsWith("#/") ? h.slice(2) : "";
  const qIdx = raw.indexOf("?");
  const path = qIdx >= 0 ? raw.slice(0, qIdx) : raw;
  return {
    route: path || DEFAULT_ROUTE,
    query: new URLSearchParams(qIdx >= 0 ? raw.slice(qIdx + 1) : ""),
  };
}

function currentRoute(): string {
  return splitHash().route;
}

/** 当前 hash 的筛选查询串（route 后 `?` 段）；hashchange 驱动刷新——同路径
 * 仅参数变化也产出新 URLSearchParams（引用不变性由调用方按需比较）。 */
export function useHashQuery(scope?: string): [URLSearchParams,
                                 (patch: Record<string, string | undefined>) => void] {
  const [query, setQuery] = useState(() => {
    const location = splitHash();
    return scope === undefined || scope === location.route ? location.query : new URLSearchParams();
  });

  useEffect(() => {
    const onChange = () => {
      const location = splitHash();
      if (scope === undefined || scope === location.route) setQuery(location.query);
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, [scope]);

  const patch = useCallback((changes: Record<string, string | undefined>) => {
    const { route, query: cur } = splitHash();
    if (scope !== undefined && scope !== route) return;
    const next = new URLSearchParams(cur);
    for (const [key, value] of Object.entries(changes)) {
      if (value === undefined) {
        next.delete(key);
      } else {
        next.set(key, value);
      }
    }
    const qs = next.toString();
    const url = qs ? `#/${route}?${qs}` : `#/${route}`;
    // W1-2（整体层补全）：仅参数变化走 replaceState——筛选操作不刷爆后退
    // 栈（路由变化仍是 navigate 的 push 语义不动）；replaceState 不触发
    // hashchange，故同步 setState 刷新（外部变更仍走 hashchange 监听）。
    // W3（评审交互口径①）：state 必须透传 history.state——传 null 会擦掉
    // entryState 依赖的 afEntry 身份（筛选操作后 goBack 丢选中态）。
    history.replaceState(history.state, "", url);
    setQuery(splitHash().query);
  }, [scope]);

  return [query, patch];
}

/** face 作用域筛选读写（Mac 终审钉 N1）：在 useHashQuery 之上固化「写侧
 * 键白名单 + 读侧未知键忽略/非法值回默认并清理地址」。地址清理在 **effect**
 * 中执行（渲染纯性——渲染期只算不写；replaceState 不触发 hashchange，外部
 * 变更仍走 hashchange 监听）。读出值恒属 allowed 枚举（调用方免二次校验）。 */
export function useFaceQuery(
  allowed: Record<string, readonly string[]>,
  scope?: string,
): [Record<string, string>, (patch: Record<string, string | undefined>) => void] {
  const [query, patchQuery] = useHashQuery(scope);
  const values: Record<string, string> = {};
  const cleanup = new URLSearchParams(query);
  let dirty = false;
  for (const [key, enums] of Object.entries(allowed)) {
    const raw = query.get(key);
    if (raw === null) {
      cleanup.delete(key);                 // 缺省键不回写（保持地址干净）
      continue;
    }
    // M-1（:41「重复键回到默认值并清理」）：同键多值=非法形态，回默认+删键
    if (query.getAll(key).length > 1 || !enums.includes(raw)) {
      values[key] = enums[0];              // 非法 → 静默回默认
      cleanup.delete(key);                 // 清理地址（不残留非法值）
      dirty = true;
    } else {
      values[key] = raw;
    }
  }
  for (const key of [...cleanup.keys()]) {
    if (!(key in allowed)) {
      cleanup.delete(key);                 // 未知键忽略并清理（本 face 作用域外）
      dirty = true;
    }
  }
  const { route } = splitHash();
  const cleanQs = cleanup.toString();
  const cleanUrl = cleanQs ? `#/${route}?${cleanQs}` : `#/${route}`;
  useEffect(() => {
    // W3（评审交互口径①）：透传 history.state——null 会擦 entryState 的 afEntry
    // Back can change the address while the dirty source workbench stays mounted.
    const activeRoute = currentRoute();
    if (dirty && route === activeRoute && (scope === undefined || scope === activeRoute)) {
      history.replaceState(history.state, "", cleanUrl);
    }
  });
  const patch = useCallback((changes: Record<string, string | undefined>) => {
    const scoped: Record<string, string | undefined> = {};
    for (const [key, value] of Object.entries(changes)) {
      if (key in allowed && (value === undefined || allowed[key].includes(value))) {
        scoped[key] = value;              // 写侧白名单：越界键拒写（结构安全）
      }
    }
    patchQuery(scoped);
  }, [allowed, patchQuery]);
  return [values, patch];
}

export function useHashRoute(): [string, (route: string) => void] {
  const [route, setRoute] = useState(currentRoute);

  useEffect(() => {
    const onChange = () => setRoute(currentRoute());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);

  const navigate = useCallback((next: string) => {
    const { route: cur, query } = splitHash();
    if (next === cur && query.toString()) {
      // 同路由 navigate 保留既有筛选（防误清用户状态）；跨路由写裸 hash
      //（query 属于来源工作台，语义不跨路由携带）
      window.location.hash = `#/${next}?${query.toString()}`;
    } else {
      window.location.hash = `#/${next}`;
    }
    // W3（§4 离开守卫）：路由项打 afEntry 标（seq 单调）——Shell 守卫据
    // history.state 的 seq 差判定 Back/Forward 方向以撤销（forward()/back()）。
    tagNewHistoryEntry();
  }, []);

  return [route, navigate];
}

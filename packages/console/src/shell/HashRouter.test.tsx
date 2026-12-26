import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useHashRoute } from "./HashRouter";

afterEach(() => {
  window.location.hash = "";
});

describe("useHashRoute", () => {
  it("无 hash 时缺省落在 status", () => {
    const { result } = renderHook(() => useHashRoute());
    expect(result.current[0]).toBe("status");
  });

  it("navigate 写入 hash 并同步 route（hashchange 异步派发语义）", () => {
    const { result } = renderHook(() => useHashRoute());
    act(() => {
      result.current[1]("models");
      // jsdom/浏览器均为异步派发：显式触发同步断言
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(window.location.hash).toBe("#/models");
    expect(result.current[0]).toBe("models");
  });

  it("外部 hash 变更（浏览器前进/后退/手动改址）跟随", () => {
    const { result } = renderHook(() => useHashRoute());
    act(() => {
      window.location.hash = "#/routing";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(result.current[0]).toBe("routing");
  });

  it("已知 hash 前缀 #/ 直接解析", () => {
    window.location.hash = "#/requests";
    const { result } = renderHook(() => useHashRoute());
    expect(result.current[0]).toBe("requests");
  });
});

// W1 · T-21（FR-21，0.1.60）：HashRouter 参数化——path/params 拆分；
// 保留 useHashRoute 二元返回与既有调用方式；新增独立筛选读写入口。
// （phase-4 实施补充：先落兼容测试，再拆解析；同路径仅参数变化也要刷新筛选。）
import { useFaceQuery, useHashQuery } from "./HashRouter";

describe("W1 useHashRoute 参数兼容", () => {
  it("#/usage?window=day → route=usage（问号不炸 route 解析）", () => {
    window.location.hash = "#/usage?window=day";
    const { result } = renderHook(() => useHashRoute());
    expect(result.current[0]).toBe("usage");
  });

  it("navigate 同路由保留既有 query（防误清用户筛选）；跨路由写裸 hash", () => {
    window.location.hash = "#/usage?window=day";
    const { result } = renderHook(() => useHashRoute());
    act(() => {
      result.current[1]("usage");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(window.location.hash).toBe("#/usage?window=day");
    act(() => {
      result.current[1]("pools");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(window.location.hash).toBe("#/pools");
    expect(result.current[0]).toBe("pools");
  });
});

describe("W1 useHashQuery 独立筛选读写", () => {
  it("读当前 hash 参数（无参数=空表）", () => {
    window.location.hash = "#/usage?window=day&x=1";
    const { result } = renderHook(() => useHashQuery());
    expect(result.current[0].get("window")).toBe("day");
    expect(result.current[0].get("x")).toBe("1");
  });

  it("同路径仅参数变化也刷新（hashchange 派生，不只观察 route）", () => {
    window.location.hash = "#/usage";
    const { result } = renderHook(() => useHashQuery());
    expect(result.current[0].get("window")).toBeNull();
    act(() => {
      window.location.hash = "#/usage?window=month";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(result.current[0].get("window")).toBe("month");
  });

  it("patch 合并写回（route 保持；undefined 删键）", () => {
    window.location.hash = "#/usage?window=day";
    const { result } = renderHook(() => useHashQuery());
    act(() => {
      result.current[1]({ window: "month", pool: "fabric-a" });
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(window.location.hash).toBe("#/usage?window=month&pool=fabric-a");
    act(() => {
      result.current[1]({ pool: undefined });
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(window.location.hash).toBe("#/usage?window=month");
    expect(result.current[0].get("pool")).toBeNull();
  });
});

describe("W1 useHashQuery 边角（评审 W1-4）", () => {
  it("#/usage?（空参数段）→ route=usage、参数空表", () => {
    window.location.hash = "#/usage?";
    const { result: r } = renderHook(() => useHashRoute());
    const { result: q } = renderHook(() => useHashQuery());
    expect(r.current[0]).toBe("usage");
    expect([...q.current[0].keys()]).toEqual([]);
  });

  it("#/?x=1（默认路由带参）→ route=status 且参数在", () => {
    window.location.hash = "#/?x=1";
    const { result: r } = renderHook(() => useHashRoute());
    const { result: q } = renderHook(() => useHashQuery());
    expect(r.current[0]).toBe("status");
    expect(q.current[0].get("x")).toBe("1");
  });

  it("#/usage?&&（仅分隔符无键值对）→ 参数空表不炸", () => {
    window.location.hash = "#/usage?&&";
    const { result: q } = renderHook(() => useHashQuery());
    expect([...q.current[0].keys()]).toEqual([]);
  });

  it("patch 用 replaceState（不产生新的 history 条目——筛选不刷爆后退栈）", () => {
    window.location.hash = "#/usage";
    renderHook(() => useHashQuery());
    const before = history.length;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    const { result: q } = renderHook(() => useHashQuery());
    act(() => {
      q.current[1]({ window: "day" });
    });
    // replaceState 不 push：history.length 不变（hash 赋值会 +1）
    expect(history.length).toBe(before);
    expect(window.location.hash).toBe("#/usage?window=day");
  });

  it("patch 保留 history.state（afEntry 身份不被擦——W3 评审交互口径①）", () => {
    window.location.hash = "#/usage";
    // 模拟 entryState 打过标的 entry（tagNewHistoryEntry 写入 afEntry）
    window.history.replaceState({ afEntry: "afEntry:usage:7" }, "");
    renderHook(() => useHashQuery());
    act(() => {
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    const { result: q } = renderHook(() => useHashQuery());
    act(() => {
      q.current[1]({ window: "day" });   // 筛选操作 = patch = replaceState
    });
    expect(window.location.hash).toBe("#/usage?window=day");
    expect((window.history.state as { afEntry?: string }).afEntry).toBe("afEntry:usage:7");
  });
});

describe("W1 useFaceQuery（Mac 终审钉 N1）", () => {
  const FACE = { window: ["24h", "day", "month"] as const,
                 cost_window: ["24h", "7d", "30d"] as const };

  it("守卫等待期间保留来源筛选，且不改写目标历史项", () => {
    window.history.replaceState(null, "", "#/usage?cost_window=7d");
    const { result } = renderHook(() => useFaceQuery(FACE, "usage"));
    act(() => {
      window.history.replaceState(null, "", "#/pools?pool=fabric-a");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
      result.current[1]({ cost_window: "30d" });
    });
    expect(window.location.hash).toBe("#/pools?pool=fabric-a");
    expect(result.current[0].cost_window).toBe("7d");
  });

  it("非法值回默认并清理地址（不残留）", () => {
    window.location.hash = "#/usage?window=bogus";
    const { result } = renderHook(() => useFaceQuery(FACE));
    expect(result.current[0].window).toBe("24h");
    expect(window.location.hash).toBe("#/usage");   // 清理地址
  });

  it("未知键忽略并清理；合法值原样读出", () => {
    window.location.hash = "#/usage?window=day&secret=x&dup=a&dup=b";
    const { result } = renderHook(() => useFaceQuery(FACE));
    expect(result.current[0]).toEqual({ window: "day" });
    expect(window.location.hash).toBe("#/usage?window=day");
  });

  it("写侧白名单：越界键/越界值拒写", () => {
    window.location.hash = "#/usage";
    const { result } = renderHook(() => useFaceQuery(FACE));
    act(() => {
      result.current[1]({ window: "day", evil: "1", cost_window: "bogus" });
    });
    expect(window.location.hash).toBe("#/usage?window=day");
  });
});

describe("W2 useFaceQuery 重复键（M-1，:41 差一钉）", () => {
  it("?window=day&window=month → 回默认并清理地址", () => {
    window.location.hash = "#/usage?window=day&window=month";
    const { result } = renderHook(() => useFaceQuery({
      window: ["24h", "day", "month"] as const }));
    expect(result.current[0].window).toBe("24h");
    expect(window.location.hash).toBe("#/usage");
  });
});

// W2-2（AC-22/:42）：按历史项内存态——goBack 保选中行 / reload 不恢复两例分测。
import { useEntryState, resetEntryCacheForTest, tagNewHistoryEntry } from "./entryState";

describe("W2 useEntryState 按历史项内存态", () => {
  afterEach(() => resetEntryCacheForTest());

  it("goBack 命中原历史项 → 选中行读回（AC-22）", () => {
    window.location.hash = "#/usage";
    tagNewHistoryEntry();
    const { result } = renderHook(() => useEntryState<string | null>("sel", null));
    act(() => { result.current[1]("fabric-a"); });
    expect(result.current[0]).toBe("fabric-a");
    // 模拟前进到新历史项再返回：回填 entry1 身份 + popstate
    const entry1 = (window.history.state as { afEntry?: string }).afEntry;
    act(() => {
      window.history.replaceState({ afEntry: "e999" }, "");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(result.current[0]).toBeNull();      // 新历史项无载荷=初始
    act(() => {
      window.history.replaceState({ afEntry: entry1 }, "");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(result.current[0]).toBe("fabric-a"); // goBack 读回
  });

  it("reload（载荷缓存清空）→ 不恢复选中行（:42 只恢复白名单筛选）", () => {
    window.location.hash = "#/usage";
    tagNewHistoryEntry();
    const { result } = renderHook(() => useEntryState<string | null>("sel", null));
    act(() => { result.current[1]("fabric-a"); });
    resetEntryCacheForTest();                  // 模拟 reload 内存清空
    act(() => { window.dispatchEvent(new PopStateEvent("popstate")); });
    expect(result.current[0]).toBeNull();
  });
});

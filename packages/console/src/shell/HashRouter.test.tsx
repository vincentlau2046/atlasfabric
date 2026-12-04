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

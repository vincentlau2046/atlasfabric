import { afterEach, describe, expect, it, vi } from "vitest";
import {
  setConsolePassword,
  consoleLogin,
  changeConsolePassword,
  toggleCache,
  toggleAutoSwitch,
} from "./settings";

/* /admin/security|keys|cache|auto-switch 设置页端点类型化客户端（P2 槽位5；
 * 契约源 = InferFabric api-spec/openapi.yaml 授权设置段）。重点钉：
 * 改密两跳第二跳必须携 X-CSRF-Token 头；密码只进请求体。 */

function jsonResponse(body: unknown, status = 200, headers?: Record<string, string>) {
  return new Response(JSON.stringify(body), { status, headers });
}

afterEach(() => vi.unstubAllGlobals());

describe("/admin/* 设置页类型化客户端", () => {
  it("console-password：POST {new_password}，解析 provisioned", async () => {
    const mock = vi.fn(async (_url: string, _init?: RequestInit) => jsonResponse({ status: "ok", provisioned: true }));
    vi.stubGlobal("fetch", mock);
    const r = await setConsolePassword("pw-12-bytes-long");
    expect(mock.mock.calls[0]![0]).toBe("/admin/security/console-password");
    expect(JSON.parse(String(mock.mock.calls[0]![1]?.body))).toEqual({ new_password: "pw-12-bytes-long" });
    expect(r).toEqual({ status: "ok", provisioned: true });
  });

  it("keys/login：POST {password}，解析 csrf + expires_in", async () => {
    const mock = vi.fn(async (_url: string, _init?: RequestInit) => jsonResponse({ csrf: "tok-1", expires_in: 900 }));
    vi.stubGlobal("fetch", mock);
    const r = await consoleLogin("cur-pw");
    expect(mock.mock.calls[0]![0]).toBe("/admin/keys/login");
    expect(JSON.parse(String(mock.mock.calls[0]![1]?.body))).toEqual({ password: "cur-pw" });
    expect(r).toEqual({ csrf: "tok-1", expires_in: 900 });
  });

  it("keys/password：携 X-CSRF-Token 头 + {current_password,new_password} 体", async () => {
    const mock = vi.fn(async (_url: string, _init?: RequestInit) => jsonResponse({ status: "ok" }));
    vi.stubGlobal("fetch", mock);
    const r = await changeConsolePassword("cur", "next-12-bytes", "tok-1");
    expect(mock.mock.calls[0]![0]).toBe("/admin/keys/password");
    const headers = new Headers(mock.mock.calls[0]![1]?.headers);
    expect(headers.get("X-CSRF-Token")).toBe("tok-1");
    expect(JSON.parse(String(mock.mock.calls[0]![1]?.body)))
      .toEqual({ current_password: "cur", new_password: "next-12-bytes" });
    expect(r).toEqual({ status: "ok" });
  });

  it("cache/toggle：无体 POST，解析 cache_enabled", async () => {
    const mock = vi.fn(async (_url: string, _init?: RequestInit) => jsonResponse({ cache_enabled: true }));
    vi.stubGlobal("fetch", mock);
    expect(await toggleCache()).toEqual({ cache_enabled: true });
    expect(mock.mock.calls[0]![1]?.method).toBe("POST");
  });

  it("auto-switch/toggle：解析 source/env_locked/hint", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => jsonResponse(
      { auto_switch: false, source: "env", env_locked: true, hint: "重启后回到 env 值" })));
    expect(await toggleAutoSwitch()).toEqual(
      { auto_switch: false, source: "env", env_locked: true, hint: "重启后回到 env 值" });
  });
});

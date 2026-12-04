import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./client";
import {
  fetchDeployOptions,
  searchDeployModels,
  startDeployDownload,
  fetchDeployDownloadStatus,
  setModelAutostart,
  fetchLocalModels,
  deployModel,
  pullModel,
  wizardErrorInfo,
} from "./wizard";

/* /admin/deploy/* + /deploy + /pull + /local-models 类型化客户端契约（P2 槽位4）：
 * 向导五步流 + 旧版表单共用；错误形态 {error, code?, choices?}（select_file
 * 变体选择）；/deploy /pull 逻辑失败经 HTTP 200 {status:"error"} 返回——
 * 客户端不抛、不判，消费方（Panel）判 status。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

describe("wizard 类型化客户端（P2 槽位4）", () => {
  it("options：GET 解析收窄选项", async () => {
    const payload = {
      capabilities: ["llm", "embedding", "tts", "asr", "ocr"],
      engines: [{ id: "llama_cpp", label: "llama.cpp", available: true }],
      platform: { os: "darwin", arch: "arm64", nvidia: false },
      deployment_modes: { llama_cpp: ["local-gguf", "packs-catalog"] },
    };
    const fetchMock = vi.fn(async (_url: string | URL) => jsonResponse(payload));
    vi.stubGlobal("fetch", fetchMock);
    const data = await fetchDeployOptions();
    expect(String(fetchMock.mock.calls[0][0])).toBe("/admin/deploy/options");
    expect(data.engines[0].id).toBe("llama_cpp");
    expect(data.platform.nvidia).toBe(false);
  });

  it("search：GET 带 q/page query", async () => {
    const payload = {
      models: [{ id: "org/name", name: "name", downloads: 12, capability_guess: "llm", pipeline: null }],
      total: 1,
    };
    const fetchMock = vi.fn(async (url: string | URL) => {
      expect(String(url)).toBe("/admin/deploy/search?q=" + encodeURIComponent("qwen 3") + "&page=2");
      return jsonResponse(payload);
    });
    vi.stubGlobal("fetch", fetchMock);
    const data = await searchDeployModels("qwen 3", 2);
    expect(data.total).toBe(1);
    expect(data.models[0].id).toBe("org/name");
  });

  it("download：POST {model_id, path?}——path 空省略；select_file 错误结构化透出", async () => {
    const fetchMock = vi.fn(async (_url: string | URL, init?: RequestInit) => {
      expect(JSON.parse(String(init?.body))).toEqual({ model_id: "org/name" });
      return jsonResponse({
        download_id: "abc", model_id: "org/name",
        dest_dir: "/ws/models/org__name", total_bytes: 5,
        files: [{ path: "m.gguf", size: 5, source: "https://x" }],
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    const data = await startDeployDownload({ modelId: "org/name" });
    expect(data.download_id).toBe("abc");

    const err = new ApiError(400, "API 400: variants", JSON.stringify({
      error: "multiple gguf variants", code: "select_file",
      choices: ["q4.gguf", "q8.gguf"],
    }));
    const info = wizardErrorInfo(err);
    expect(info.message).toBe("multiple gguf variants");
    expect(info.code).toBe("select_file");
    expect(info.choices).toEqual(["q4.gguf", "q8.gguf"]);
  });

  it("download/status：GET 带 download_id query", async () => {
    const fetchMock = vi.fn(async (url: string | URL) => {
      expect(String(url)).toBe("/admin/deploy/download/status?download_id=abc");
      return jsonResponse({
        stage: "downloading", model_id: "org/name", files_total: 2,
        files_done: 1, current_file: "a.gguf", error: null, dest_dir: "/d",
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    const st = await fetchDeployDownloadStatus("abc");
    expect(st.stage).toBe("downloading");
    expect(st.files_done).toBe(1);
  });

  it("autostart：POST {name, enabled} 严格 bool", async () => {
    const fetchMock = vi.fn(async (_url: string | URL, init?: RequestInit) => {
      expect(JSON.parse(String(init?.body))).toEqual({ name: "m", enabled: true });
      return jsonResponse({ status: "ok", model: "m", autostart: true, reload: "ok" });
    });
    vi.stubGlobal("fetch", fetchMock);
    const data = await setModelAutostart({ name: "m", enabled: true });
    expect(data.reload).toBe("ok");
  });

  it("local-models：GET /local-models（configured 判重用）", async () => {
    const fetchMock = vi.fn(async (url: string | URL) => {
      expect(String(url)).toBe("/local-models");
      return jsonResponse({ discovered: [], configured: ["org__name"] });
    });
    vi.stubGlobal("fetch", fetchMock);
    const data = await fetchLocalModels();
    expect(data.configured).toEqual(["org__name"]);
  });

  it("deploy：POST /deploy {name, type}——200 逻辑失败原样透出（不抛）", async () => {
    const fetchMock = vi.fn(async (_url: string | URL, init?: RequestInit) => {
      expect(JSON.parse(String(init?.body))).toEqual({ name: "m", type: "vllm" });
      return jsonResponse({ status: "switched", port: 8001 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const ok = await deployModel({ name: "m", type: "vllm" });
    expect(ok.status).toBe("switched");
    // 后端逻辑失败也是 HTTP 200——客户端原样透出，Panel 判 status
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ status: "error", message: "boom" })));
    const bad = await deployModel({ name: "m", type: "vllm" });
    expect(bad.status).toBe("error");
  });

  it("pull：POST /pull {name, framework}——status=pulled 判成功", async () => {
    const fetchMock = vi.fn(async (_url: string | URL, init?: RequestInit) => {
      expect(JSON.parse(String(init?.body))).toEqual({ name: "qwen2.5:7b", framework: "ollama" });
      return jsonResponse({ status: "pulled", message: "ok" });
    });
    vi.stubGlobal("fetch", fetchMock);
    const data = await pullModel({ name: "qwen2.5:7b", framework: "ollama" });
    expect(data.status).toBe("pulled");
  });

  it("wizardErrorInfo：{error} 人话透出；install legacy 流 {message} 兜底；非 JSON/非 ApiError → HTTP 短语", () => {
    expect(wizardErrorInfo(new ApiError(502, "API 502: x", JSON.stringify({ error: "search_failed: timeout", code: "search_failed" }))))
      .toMatchObject({ message: "search_failed: timeout", code: "search_failed" });
    expect(wizardErrorInfo(new ApiError(400, "API 400", JSON.stringify({ error: "bad" }))))
      .toMatchObject({ message: "bad" });
    // /admin/packs/install legacy 流（{name,type}）失败载荷：{status:"error", message}——无 error 键
    expect(wizardErrorInfo(new ApiError(400, "API 400", JSON.stringify({ status: "error", message: "engine missing" }))))
      .toMatchObject({ message: "engine missing" });
    expect(wizardErrorInfo(new ApiError(409, "API 409", JSON.stringify({ affected: 1 }))).message).toBe("HTTP 409");
    expect(wizardErrorInfo(new ApiError(500, "boom", "boom")).message).toBe("boom");
    expect(wizardErrorInfo(new Error("net")).message).toBe("net");
  });
});

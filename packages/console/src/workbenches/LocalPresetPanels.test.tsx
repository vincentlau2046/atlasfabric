/** AtlasInferScenarioSwitcher & AtlasInferPresetImportCard 单元测试（0.1.79）。
 * 夹具严格脱敏（合成 example-model-a / example-model-b）。 */
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AtlasInferPresetImportCard, AtlasInferScenarioSwitcher } from "./LocalPresetPanels";
import { SceneSwitcherBar } from "./SceneSwitcherBar";
import type { EngineSpec } from "../api/af/engines";

afterEach(() => {
  vi.unstubAllGlobals();
});

const SYNTH_CATALOG = {
  schema_version: 1,
  engine_version: "0.2.27",
  default_image: "af-synthetic/atlasinfer:0.2.27",
  min_builtin_context_tokens: 262144,
  models: {
    "example-model-a": {
      display_name: "Synthetic Model A",
      scenarios: {
        model_a_512k_c6: { display_name: "512K C6" },
        model_a_1m_c2: { display_name: "1M C2" },
      },
    },
    "example-model-b": {
      display_name: "Synthetic Model B",
      scenarios: {
        model_b_256k_c12: { display_name: "256K C12" },
      },
    },
  },
  presets: [
    {
      preset_id: "example-model-a/workstation-512k-c6",
      model_id: "example-model-a",
      name: "workstation-512k-c6",
      display_name: "Model A 512K C6",
      scenario: "model_a_512k_c6",
      recommended: true,
      summary: "Primary 512K workstation",
      tuning: { "max-context": 524288, "max-concurrency": 6 },
      resources: { min_vram_gib: 32, estimated_vram_mib: 29900, vram_free_mib: 2200, vram_kv_mib: 6656 },
    },
    {
      preset_id: "example-model-a/monorepo-1m-c2",
      model_id: "example-model-a",
      name: "monorepo-1m-c2",
      display_name: "Model A 1M C2",
      scenario: "model_a_1m_c2",
      recommended: false,
      summary: "Dual 1M full VRAM",
      tuning: { "max-context": 1048576, "max-concurrency": 2, "prefill-chunk": 512 },
      resources: { min_vram_gib: 32, estimated_vram_mib: 29150, vram_free_mib: 3000, vram_kv_mib: 7680 },
    },
    {
      preset_id: "example-model-b/swarm-256k-c12",
      model_id: "example-model-b",
      name: "swarm-256k-c12",
      display_name: "Model B 256K C12",
      scenario: "model_b_256k_c12",
      recommended: true,
      summary: "12-way 256K swarm",
      tuning: { "max-context": 262144, "max-concurrency": 12 },
      resources: { min_vram_gib: 32, estimated_vram_mib: 30600, vram_free_mib: 1550, vram_kv_mib: 6800 },
    },
  ],
};

function makePlan(presetId: string, ok = true) {
  return {
    ok,
    preset_id: presetId,
    model_id: presetId.split("/")[0],
    scenario: "synth_scenario",
    tuning: { "max-context": 524288, "max-concurrency": 6 },
    tuning_ini: `# managed\nmax-context = 524288\n`,
    resources: {
      min_vram_gib: 32,
      estimated_vram_mib: 29900,
      vram_free_mib: 2200,
      vram_kv_mib: 6656,
      ram_streamed_kv_mib: 0,
      ram_safe_ceiling_mib: 38912,
      ram_workload_demand_mib: 16384,
      ram_hot_kv_mib: 16384,
      disk_kv_gib: 64,
      host_ram_mib: 65536,
      host_ram_source: "detected",
      gpu_vram_mib: 32607,
      gpu_vram_source: "detected",
    },
    warnings: [],
    blocking_errors: ok ? [] : [{ code: "insufficient_host_ram", message: "RAM 不足" }],
  };
}

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("LocalPresetPanels (0.1.79)", () => {
  it("lists only own model scenarios and triggers one-click switch & start", async () => {
    const user = userEvent.setup();
    const switchCalls: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = new URL(String(input), "http://localhost").pathname;
        if (path === "/admin/engines/presets") {
          return new Response(JSON.stringify(SYNTH_CATALOG), { status: 200 });
        }
        if (path === "/admin/engines/presets/plan") {
          const b = JSON.parse(String(init?.body ?? "{}")) as { preset_id: string };
          return new Response(JSON.stringify(makePlan(b.preset_id)), { status: 200 });
        }
        if (path === "/admin/engines/presets/switch") {
          const b = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
          switchCalls.push(b);
          return new Response(
            JSON.stringify({
              ok: true,
              engine_id: b.engine_id,
              preset_id: b.preset_id,
              scenario: "model_a_1m_c2",
              revision: 2,
              tuning_path: "/tmp/eng-a.conf",
              started: Boolean(b.start),
              lifecycle: b.start ? { status: "started" } : null,
            }),
            { status: 200 },
          );
        }
        return new Response("{}", { status: 404 });
      }),
    );

    const spec: EngineSpec = {
      type: "docker",
      managed_adapter: "atlasinfer",
      models: ["example-model-a"],
      port: 18090,
      gpu_role: "exclusive",
      launch: { argv: [] },
    };
    const onSwitched = vi.fn();

    wrap(
      <AtlasInferScenarioSwitcher
        engineId="eng-a"
        spec={spec}
        revision={1}
        running={false}
        onSwitched={onSwitched}
      />,
    );

    const sel = (await screen.findByTestId("engine-scenario-select-eng-a")) as HTMLSelectElement;
    // 严格只含 example-model-a 的 2 个独立场景（不含 example-model-b）
    expect(sel.options).toHaveLength(2);
    expect(Array.from(sel.options).map((o) => o.value)).toEqual([
      "example-model-a/workstation-512k-c6",
      "example-model-a/monorepo-1m-c2",
    ]);

    await user.selectOptions(sel, "example-model-a/monorepo-1m-c2");
    expect(await screen.findByTestId("switcher-eng-a-plan-status")).toHaveTextContent("零 Swap");

    await user.click(screen.getByTestId("preset-switch-and-start-eng-a"));
    expect(await screen.findByTestId("preset-switch-feedback-eng-a")).toHaveTextContent("monorepo-1m-c2");
    expect(onSwitched).toHaveBeenCalledTimes(1);
    expect(switchCalls).toEqual([
      {
        engine_id: "eng-a",
        preset_id: "example-model-a/monorepo-1m-c2",
        expected_revision: 1,
        start: true,
      },
    ]);
  });

  it("refreshes independent scenarios when switching model in catalog import card and blocks on plan error", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = new URL(String(input), "http://localhost").pathname;
        if (path === "/admin/engines/presets") {
          return new Response(JSON.stringify(SYNTH_CATALOG), { status: 200 });
        }
        if (path === "/admin/engines/presets/plan") {
          const b = JSON.parse(String(init?.body ?? "{}")) as { preset_id: string };
          const ok = !b.preset_id.startsWith("example-model-b/");
          return new Response(JSON.stringify(makePlan(b.preset_id, ok)), { status: 200 });
        }
        return new Response("{}", { status: 404 });
      }),
    );

    wrap(<AtlasInferPresetImportCard revision={0} onImported={vi.fn()} />);

    const modelSel = (await screen.findByTestId("preset-catalog-model-select")) as HTMLSelectElement;
    const presetSel = screen.getByTestId("preset-catalog-preset-select") as HTMLSelectElement;
    expect(presetSel.options).toHaveLength(2);

    await user.selectOptions(modelSel, "example-model-b");
    await waitFor(() => expect(presetSel.options).toHaveLength(1));
    expect(presetSel.value).toBe("example-model-b/swarm-256k-c12");
    expect(await screen.findByTestId("catalog-plan-errors")).toHaveTextContent("insufficient_host_ram");
  });

  it("SceneSwitcherBar supports one-click stop, switch confirmation + polling, and custom preset save/delete", async () => {
    const user = userEvent.setup();
    const switchBodies: unknown[] = [];
    const stopBodies: unknown[] = [];
    const customSaves: unknown[] = [];
    const customDeletes: string[] = [];

    const scenesStatus = {
      revision: 3,
      host: {
        gpu_name: "Synthetic 32G",
        vram_used_mb: 29900,
        vram_total_mb: 32607,
        host_ram_mib: 65536,
        gpu_mode: "active",
      },
      active_scene: {
        engine_id: "eng-a",
        model_id: "example-model-a",
        model_display_name: "Synthetic Model A",
        preset_id: "example-model-a/workstation-512k-c6",
        scene_id: "eng-a@workstation-512k-c6",
        gpu_key: "GPU-SYNTH-0000",
        health: "healthy",
        drift: false,
      },
      gpus: [],
      engines: [
        {
          engine_id: "eng-a",
          model_id: "example-model-a",
          model_display_name: "Synthetic Model A",
          gpu_key: "GPU-SYNTH-0000",
          ownership: "owned",
          pid: 4242,
          health: "healthy",
          declared_preset_id: "example-model-a/workstation-512k-c6",
          running_preset_id: "example-model-a/workstation-512k-c6",
          last_verified_preset_id: "example-model-a/workstation-512k-c6",
          preset_fingerprint: "a".repeat(64),
          running_preset_fingerprint: "a".repeat(64),
          drift: false,
          active_scene_id: "eng-a@workstation-512k-c6",
          available_presets: [
            {
              preset_id: "example-model-a/workstation-512k-c6",
              scene_id: "eng-a@workstation-512k-c6",
              name: "workstation-512k-c6",
              recommended: true,
              custom: false,
              max_context: 524288,
              max_concurrency: 6,
              estimated_vram_mib: 29900,
              recommended_host_cache_mib: 16384,
              recommended_disk_kv_gib: 64,
            },
            {
              preset_id: "example-model-a/monorepo-1m-c2",
              scene_id: "eng-a@monorepo-1m-c2",
              name: "monorepo-1m-c2",
              recommended: false,
              custom: false,
              max_context: 1048576,
              max_concurrency: 2,
              estimated_vram_mib: 29150,
              recommended_host_cache_mib: 16384,
              recommended_disk_kv_gib: 64,
            },
            {
              preset_id: "custom:example-model-a/my-c4",
              scene_id: "eng-a@custom:my-c4",
              name: "my-c4",
              recommended: false,
              custom: true,
              max_context: 524288,
              max_concurrency: 4,
              estimated_vram_mib: 29500,
              recommended_host_cache_mib: 16384,
              recommended_disk_kv_gib: 64,
            },
          ],
        },
      ],
      active_jobs: [],
      recent_jobs: [],
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(String(input), "http://localhost");
        const path = url.pathname;
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/admin/engines/scenes/status") {
          return new Response(JSON.stringify(scenesStatus), { status: 200 });
        }
        if (path === "/admin/engines/presets/plan") {
          const b = JSON.parse(String(init?.body ?? "{}")) as { preset_id: string };
          return new Response(JSON.stringify(makePlan(b.preset_id)), { status: 200 });
        }
        if (path === "/admin/engines/scenes/switch" && method === "POST") {
          const b = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
          switchBodies.push(b);
          return new Response(
            JSON.stringify({
              job_id: "abcdef0123456789",
              action: "switch",
              transition_kind: "same_model_mode",
              gpu_key: "GPU-SYNTH-0000",
              source_engine_id: "eng-a",
              source_preset_id: "example-model-a/workstation-512k-c6",
              source_scene_id: "eng-a@workstation-512k-c6",
              target_engine_id: "eng-a",
              target_preset_id: "example-model-a/monorepo-1m-c2",
              target_scene_id: "eng-a@monorepo-1m-c2",
              stage: "committed",
              stages_history: [{ stage: "preflight", started_at: "2027-01-02T00:00:00Z" }],
              auto_rollback: true,
              cache_preserved: true,
            }),
            { status: 202 },
          );
        }
        if (path === "/admin/engines/scenes/jobs/abcdef0123456789") {
          return new Response(
            JSON.stringify({
              job_id: "abcdef0123456789",
              action: "switch",
              transition_kind: "same_model_mode",
              gpu_key: "GPU-SYNTH-0000",
              source_engine_id: "eng-a",
              source_preset_id: "example-model-a/workstation-512k-c6",
              source_scene_id: "eng-a@workstation-512k-c6",
              target_engine_id: "eng-a",
              target_preset_id: "example-model-a/monorepo-1m-c2",
              target_scene_id: "eng-a@monorepo-1m-c2",
              stage: "committed",
              stages_history: [
                { stage: "preflight", started_at: "2027-01-02T00:00:00Z" },
                { stage: "committed", started_at: "2027-01-02T00:00:15Z" },
              ],
              auto_rollback: true,
              cache_preserved: true,
            }),
            { status: 200 },
          );
        }
        if (path === "/admin/engines/scenes/stop" && method === "POST") {
          stopBodies.push(JSON.parse(String(init?.body ?? "{}")));
          return new Response(JSON.stringify({ ok: true, status: "already_stopped" }), { status: 200 });
        }
        if (path === "/admin/engines/presets/custom" && method === "POST") {
          const b = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
          customSaves.push(b);
          return new Response(
            JSON.stringify({
              ok: true,
              preset: { preset_id: `custom:${String(b.model_id)}/${String(b.name)}` },
              plan: makePlan("example-model-a/workstation-512k-c6"),
            }),
            { status: 200 },
          );
        }
        if (path.startsWith("/admin/engines/presets/custom/") && method === "DELETE") {
          customDeletes.push(decodeURIComponent(path.slice("/admin/engines/presets/custom/".length)));
          return new Response(JSON.stringify({ ok: true, deleted: "custom:example-model-a/my-c4" }), { status: 200 });
        }
        return new Response("{}", { status: 404 });
      }),
    );

    wrap(<SceneSwitcherBar />);

    expect(await screen.findByTestId("scene-active-badge")).toHaveTextContent("当前在线");
    expect(screen.getByTestId("scene-host-strip")).toHaveTextContent("Synthetic 32G");

    // 点击非活跃模式胶囊 → 确认框出现 + 提交切换 + 展示阶段进度条
    await user.click(screen.getByTestId("scene-pill-eng-a-monorepo-1m-c2"));
    expect(await screen.findByTestId("scene-confirm-panel")).toHaveTextContent("eng-a@monorepo-1m-c2");
    expect(await screen.findByTestId("scene-confirm-plan")).toHaveTextContent("零 Swap");
    await user.click(screen.getByTestId("scene-confirm-submit"));

    expect(await screen.findByTestId("scene-job-stage")).toHaveTextContent("已就绪");
    expect(switchBodies).toHaveLength(1);
    expect((switchBodies[0] as Record<string, unknown>).target_scene_id).toBe("eng-a@monorepo-1m-c2");
    expect((switchBodies[0] as Record<string, unknown>).auto_rollback).toBe(true);

    // 一键停止
    await user.click(screen.getByTestId("scene-stop-active"));
    await waitFor(() => expect(stopBodies).toHaveLength(1));

    // 删除自定义模式
    await user.click(screen.getByTestId("scene-custom-delete-my-c4"));
    await waitFor(() => expect(customDeletes).toEqual(["custom:example-model-a/my-c4"]));

    // 保存自定义模式
    await user.click(screen.getByTestId("scene-custom-add-eng-a"));
    await user.type(screen.getByTestId("scene-custom-name-eng-a"), "deep-c4");
    await user.click(screen.getByTestId("scene-custom-submit-eng-a"));
    await waitFor(() => expect(customSaves).toHaveLength(1));
    expect((customSaves[0] as Record<string, unknown>).name).toBe("deep-c4");
  });
});

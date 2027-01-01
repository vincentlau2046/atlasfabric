/** AtlasInfer 分模型全长上下文典配与场景化一键切换客户端（0.1.79）。
 * 契约源：docs/architecture/af-native-api-contract.md（/admin/engines/presets*）。 */
import { apiFetch } from "../client";

export interface PresetScenarioSpec {
  display_name: string;
  vram_kv_multiplier?: number;
  recommended_disk_kv_gib?: number;
  description?: string;
}

export interface PresetModelSpec {
  display_name: string;
  model_family?: string;
  architecture?: string;
  artifact_filename?: string;
  external_ple_required?: boolean;
  external_ple_filename?: string;
  default_preset_id?: string;
  default_cache_subdir?: string;
  scenarios: Record<string, PresetScenarioSpec>;
}

export interface EnginePresetItem {
  preset_id: string;
  model_id: string;
  name: string;
  display_name: string;
  scenario: string;
  recommended?: boolean;
  summary?: string;
  tuning: Record<string, string | number | boolean>;
  resources: {
    min_vram_gib?: number;
    estimated_vram_mib?: number;
    vram_free_mib?: number;
    vram_kv_mib?: number;
    ram_streamed_kv_mib?: number;
    recommended_host_ram_gib?: number;
    recommended_host_cache_mib?: number;
    max_host_cache_mib?: number;
    recommended_disk_kv_gib?: number;
    kv_pool_tokens?: number;
  };
  verification?: {
    status?: string;
    measured_vram_mib?: number;
    measured_vram_free_mib?: number;
    swap_delta_mib?: number;
    infer_smoke?: string;
  };
}

export interface EnginePresetsCatalog {
  schema_version: number;
  catalog_id?: string;
  engine_version?: string;
  default_image?: string;
  certified_hardware?: string;
  workload_focus?: string;
  min_builtin_context_tokens: number;
  models: Record<string, PresetModelSpec>;
  presets: EnginePresetItem[];
}

export interface PresetPlanIssue {
  code: string;
  message: string;
  http?: number;
}

export interface PresetPlanResult {
  ok: boolean;
  preset_id: string;
  model_id: string;
  scenario: string;
  display_name?: string;
  recommended?: boolean;
  engine_version?: string;
  default_image?: string;
  tuning: Record<string, string | number | boolean>;
  tuning_ini: string;
  resources: {
    min_vram_gib: number;
    estimated_vram_mib?: number | null;
    vram_free_mib?: number | null;
    vram_kv_mib: number;
    ram_streamed_kv_mib: number;
    ram_safe_ceiling_mib: number;
    ram_workload_demand_mib: number;
    ram_hot_kv_mib: number;
    disk_kv_gib: number;
    kv_pool_tokens?: number | null;
    host_ram_mib: number;
    host_ram_source: string;
    gpu_vram_mib?: number | null;
    gpu_vram_source: string;
    gpu_name?: string | null;
  };
  warnings: PresetPlanIssue[];
  blocking_errors: PresetPlanIssue[];
}

export interface PresetSwitchPayload {
  engine_id: string;
  preset_id: string;
  expected_revision: number;
  start: boolean;
  disk_kv_gib?: number;
  host_ram_gib?: number;
  gpu_vram_gib?: number;
}

export interface PresetSwitchResult {
  ok: boolean;
  engine_id: string;
  preset_id: string;
  scenario: string;
  revision: number;
  tuning_path: string;
  started: boolean;
  lifecycle?: Record<string, unknown> | null;
}

export interface PresetImportPayload {
  expected_revision: number;
  preset_id: string;
  engine_id: string;
  model_path: string;
  cache_dir: string;
  device: string;
  port: number;
  admin_port: number;
  disk_kv_gib?: number;
  host_ram_gib?: number;
  gpu_vram_gib?: number;
  image?: string;
  model_sha256?: string;
  overwrite?: boolean;
  dry_run: boolean;
}

export interface PresetImportResult {
  ok: boolean;
  dry_run: boolean;
  applied: boolean;
  revision?: number;
  engine_id: string;
  preset_id: string;
  scenario: string;
  tuning_path: string;
  tuning_ini?: string;
  plan?: PresetPlanResult;
}

export async function fetchEnginePresets(adapter = "atlasinfer"): Promise<EnginePresetsCatalog> {
  const { data } = await apiFetch<EnginePresetsCatalog>(
    `/admin/engines/presets?adapter=${encodeURIComponent(adapter)}`,
  );
  return data;
}

export async function planEnginePreset(body: {
  preset_id: string;
  host_ram_gib?: number;
  gpu_vram_gib?: number;
  disk_kv_gib?: number;
}): Promise<PresetPlanResult> {
  const { data } = await apiFetch<PresetPlanResult>("/admin/engines/presets/plan", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return data;
}

export async function switchEnginePreset(body: PresetSwitchPayload): Promise<PresetSwitchResult> {
  const { data } = await apiFetch<PresetSwitchResult>("/admin/engines/presets/switch", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return data;
}

export async function importEnginePreset(body: PresetImportPayload): Promise<PresetImportResult> {
  const { data } = await apiFetch<PresetImportResult>("/admin/engines/presets/import", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return data;
}

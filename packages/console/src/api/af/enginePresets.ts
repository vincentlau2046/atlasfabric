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
  custom_presets?: EnginePresetItem[];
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

/* ---------- PR #271：自定义模式预设与场景一键启停 / 原子切换 ---------- */

export interface ScenePresetOption {
  preset_id: string;
  scene_id: string;
  name: string;
  display_name?: string | null;
  scenario?: string | null;
  recommended: boolean;
  custom: boolean;
  max_context?: number | null;
  max_concurrency?: number | null;
  estimated_vram_mib?: number | null;
  vram_free_mib?: number | null;
  ram_streamed_kv_mib?: number;
  recommended_host_cache_mib?: number | null;
  recommended_disk_kv_gib?: number | null;
}

export interface SceneEngineStatus {
  engine_id: string;
  model_id: string | null;
  model_display_name: string | null;
  gpu_key: string;
  port?: number;
  admin_port?: number;
  ownership: string;
  pid: number | string | null;
  health: string | null;
  declared_preset_id: string | null;
  running_preset_id: string | null;
  last_verified_preset_id: string | null;
  preset_fingerprint: string | null;
  running_preset_fingerprint: string | null;
  drift: boolean;
  active_scene_id: string | null;
  available_presets: ScenePresetOption[];
}

export interface SceneActiveSummary {
  engine_id: string;
  model_id: string | null;
  model_display_name: string | null;
  preset_id: string | null;
  scene_id: string | null;
  gpu_key: string;
  health: string | null;
  drift: boolean;
}

export interface SceneStageEntry {
  stage: string;
  started_at: string;
  ended_at?: string;
  duration_ms?: number;
  detail?: string;
}

export interface SceneJobSnapshot {
  job_id: string;
  action: "start" | "stop" | "switch" | string;
  transition_kind: "same_model_mode" | "cross_model_exclusive" | "cold_start" | "stop" | string;
  gpu_key: string;
  source_engine_id: string | null;
  source_preset_id: string | null;
  source_scene_id: string | null;
  target_engine_id: string | null;
  target_preset_id: string | null;
  target_scene_id: string | null;
  stage: string;
  stages_history: SceneStageEntry[];
  auto_rollback: boolean;
  cache_preserved: boolean;
  error?: { code?: string; http?: number; message?: string } | null;
  rollback_detail?: Record<string, unknown> | null;
  created_at?: string;
  updated_at?: string;
  finished_at?: string | null;
}

export interface ScenesStatusResponse {
  revision: number;
  host: {
    host_ram_mib?: number | null;
    gpu_vram_mib?: number | null;
    gpu_name?: string | null;
    gpu_present?: boolean;
    vram_used_mb?: number | null;
    vram_total_mb?: number | null;
    util_pct?: number | null;
    gpu_mode?: string;
  };
  active_scene: SceneActiveSummary | null;
  gpus: Array<{
    gpu_key: string;
    active_engine_id: string | null;
    active_preset_id: string | null;
    active_scene_id: string | null;
    in_flight_job_id: string | null;
    engines: string[];
  }>;
  engines: SceneEngineStatus[];
  active_jobs: SceneJobSnapshot[];
  recent_jobs: SceneJobSnapshot[];
}

export interface SaveCustomPresetPayload {
  target?: string;
  model_id?: string;
  name?: string;
  base_preset_id?: string;
  display_name?: string;
  max_concurrency?: number;
  max_context?: number;
  disk_kv_gib?: number;
  host_ram_gib?: number;
  gpu_vram_gib?: number;
  tuning?: Record<string, string | number | boolean>;
}

export async function fetchScenesStatus(gpu?: string): Promise<ScenesStatusResponse> {
  const qs = gpu ? `?gpu=${encodeURIComponent(gpu)}` : "";
  const { data } = await apiFetch<ScenesStatusResponse>(`/admin/engines/scenes/status${qs}`);
  return data;
}

export async function startScene(body: {
  scene_id?: string;
  preset_id?: string;
  engine_id?: string;
  request_id?: string;
  wait?: boolean;
  timeout_s?: number;
}): Promise<SceneJobSnapshot & { status?: string; ok?: boolean }> {
  const { data } = await apiFetch<SceneJobSnapshot & { status?: string; ok?: boolean }>(
    "/admin/engines/scenes/start",
    { method: "POST", body: JSON.stringify(body) },
  );
  return data;
}

export async function stopScene(body: {
  engine_id?: string;
  active?: boolean;
  gpu_uuid?: string;
  request_id?: string;
  wait?: boolean;
  timeout_s?: number;
}): Promise<SceneJobSnapshot & { status?: string; ok?: boolean }> {
  const { data } = await apiFetch<SceneJobSnapshot & { status?: string; ok?: boolean }>(
    "/admin/engines/scenes/stop",
    { method: "POST", body: JSON.stringify(body) },
  );
  return data;
}

export async function switchScene(body: {
  target_scene_id?: string;
  target_preset_id?: string;
  target_engine_id?: string;
  auto_rollback?: boolean;
  expected_revision?: number;
  request_id?: string;
  wait?: boolean;
  timeout_s?: number;
}): Promise<SceneJobSnapshot> {
  const { data } = await apiFetch<SceneJobSnapshot>("/admin/engines/scenes/switch", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return data;
}

export async function fetchSceneJob(jobId: string): Promise<SceneJobSnapshot> {
  const { data } = await apiFetch<SceneJobSnapshot>(
    `/admin/engines/scenes/jobs/${encodeURIComponent(jobId)}`,
  );
  return data;
}

export async function saveCustomPreset(body: SaveCustomPresetPayload): Promise<{
  ok: boolean;
  preset: EnginePresetItem & { custom?: boolean; preset_fingerprint?: string };
  plan: PresetPlanResult;
}> {
  const { data } = await apiFetch<{
    ok: boolean;
    preset: EnginePresetItem & { custom?: boolean; preset_fingerprint?: string };
    plan: PresetPlanResult;
  }>("/admin/engines/presets/custom", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return data;
}

export async function deleteCustomPreset(presetId: string): Promise<{ ok: boolean; deleted: string }> {
  const { data } = await apiFetch<{ ok: boolean; deleted: string }>(
    `/admin/engines/presets/custom/${encodeURIComponent(presetId)}`,
    { method: "DELETE" },
  );
  return data;
}

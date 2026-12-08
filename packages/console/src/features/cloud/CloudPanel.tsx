/** 云端厂商面板（P2 槽位10；legacy cloud.js region-A 保真移植）。
 * 结构：Provider 表（7 列 + 行内策展面板）+ 添加厂商 details（预设/手动，
 * 测试门禁）。语义锚定：
 * - 测试门禁 R1/R2：通过才放行「添加」；任一字段变更即失效（配置已变更）；
 * - 策展白名单 v6.1：勾选=可路由 / 取消=隐藏 / 手填=新增恒可路由；操作即
 *   生效（无保存按钮）；候选 checkbox 非受控（defaultChecked）——勾选态随
 *   点击即时生效，重取不回滚用户点击（legacy 原生 checkbox 同款观感）；
 * - 属性浮窗 M2-T4 diff：清空+原值存在=显式 null；0 按数字；无变更零请求；
 * - 别名浮窗 PR2：留空=移除；409 config_conflict → 刷新重试；detail 优先；
 * - 编辑浮窗 PR1：Key 留空不改 / 移除凭证=none / 连接变更 → 真实探针确认
 *   （确认弹窗暂存 pendingChanges，确认后才发送）；
 * - 发现 R3：按刷新后的候选数据自动展开（'first' 或指定 provider）；
 * - 加载失败（HTTP 错误或 200+body.error）：表内错误行 + 收起策展面板；
 * - 有意 delta（slot-8 既定配方）：UI.toast（可堆叠）→ 页内 note 条堆栈
 *   （role=status）、UI.confirm/#confirmModal → 岛内 React 弹窗（复用全局
 *   .if-modal* 类，零全局类名重定义）；确认按钮沿用 legacy 文案
 *   （danger=确认执行）。 */
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactElement,
  type RefObject,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addCloudProviderManual,
  addCloudProviderPreset,
  aliasOf,
  apiErrorMessage,
  cloudDiscover,
  cloudReload,
  cloudTest,
  classifyCloudTest,
  deleteCloudProvider,
  fetchCloudPresets,
  fetchCloudProviders,
  postProviderAlias,
  postProviderModels,
  postProviderUpdate,
  providerTest,
  summarizeProviderTest,
  type CloudModelSpec,
  type CloudPreset,
  type CloudProvider,
  type ProviderTestEntry,
} from "../../api/cloud";
import "./cloud.css";

/* ── 纯视图助手（legacy 同形） ── */

function fmtNum(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return "—";
  return Number(n).toLocaleString();
}

function fmtTime(ts: number): string {
  const d = new Date(ts);
  const p = (v: number) => (v < 10 ? "0" : "") + v;
  return p(d.getHours()) + ":" + p(d.getMinutes());
}

/** 预设 monogram（R13：icon 字段是 emoji 不渲染——拉丁名前 2 字符大写，CJK 首字符） */
export function monogram(displayName: string | undefined): string {
  const n = String(displayName || "").trim();
  if (!n) return "·";
  if (n.charCodeAt(0) < 128) return n.slice(0, 2).toUpperCase();
  return n.charAt(0);
}

function icon(name: string, size = 12): ReactElement {
  return <svg width={size} height={size}><use href={`#s-${name}`} /></svg>;
}

const TEST_STALE_PRESET = "先点「测试」验证 Key 与连接，通过后方可添加";
const TEST_STALE_MANUAL = "先点「测试连接」，通过后方可添加";

interface TestBar {
  cls: string;
  text: string;
}

/** 服务端真实探针警告（编辑连接 touchesConn 确认弹窗，文案 verbatim）。 */
const PROBE_CONFIRM = {
  title: "应用连接变更",
  body: "将用拟变更的值向上游发起真实生成探针（验证鉴权），通过后立即应用。旧凭证不会发送到新地址。",
};

type NoteKind = "ok" | "warn" | "error" | "info";
interface Note {
  id: number;
  kind: NoteKind;
  text: string;
}

/* ════════════════ 面板主体 ════════════════ */

/** 块3 T6a（S3）：行内测试徽标有效性——pass 且发起时指纹与当前一致。
 * 无指纹的存量条目一律失效（fail-closed，不沿用升级前旧结论）。 */
export function inlineTestEntryValid(
  entry: { pass: boolean; fingerprint?: string } | null | undefined,
  currentFingerprint: string | null | undefined,
): boolean {
  if (!entry || !entry.pass) return false;
  if (!entry.fingerprint || !currentFingerprint) return false;
  return entry.fingerprint === currentFingerprint;
}

export function CloudPanel({ active, activeSeq }: { active: boolean; activeSeq: number }) {
  const qc = useQueryClient();
  const presetsQ = useQuery({
    queryKey: ["cloud-presets"],
    queryFn: fetchCloudPresets,
    enabled: active,
  });
  const providersQ = useQuery({
    queryKey: ["cloud-providers"],
    queryFn: fetchCloudProviders,
    enabled: active,
  });

  /* ── note（UI.toast 有意 delta：页内状态条，可堆叠） ── */
  const [notes, setNotes] = useState<Note[]>([]);
  const nextNoteId = useRef(1);
  const pushNote = useCallback((kind: NoteKind, text: string) => {
    setNotes((ns) => [...ns.slice(-4), { id: nextNoteId.current++, kind, text }]);
  }, []);

  /* ── 预设流状态（gate = 门禁 + 结果条一体，失效规则纯更新） ── */
  const [selectedPreset, setSelectedPreset] = useState<CloudPreset | null>(null);
  const [presetKey, setPresetKey] = useState("");
  const [presetGate, setPresetGate] = useState<{ ok: boolean; bar: TestBar }>({
    ok: false,
    bar: { cls: "stale", text: TEST_STALE_PRESET },
  });
  const [presetBusy, setPresetBusy] = useState(false);

  /* ── 手动流状态 ── */
  const [mName, setMName] = useState("");
  const [mKey, setMKey] = useState("");
  const [mOpenai, setMOpenai] = useState("");
  const [mAnthropic, setMAnthropic] = useState("");
  const [mProbe, setMProbe] = useState("");
  // 块2 T5：手动表单输入的 latest-value ref——runManualTest 的 useCallback
  // 闭包持有旧值，迟到响应比对必须用当前值（否则快照恒等、守卫失效）。
  const manualInputsRef = useRef({ openai: "", anthropic: "", key: "", probe: "" });
  manualInputsRef.current = { openai: mOpenai, anthropic: mAnthropic, key: mKey, probe: mProbe };
  const [manualGate, setManualGate] = useState<{ ok: boolean; bar: TestBar }>({
    ok: false,
    bar: { cls: "stale", text: TEST_STALE_MANUAL },
  });
  const [manualBusy, setManualBusy] = useState(false);

  /* ── Provider 表 / 策展面板 ── */
  const [openProvider, setOpenProvider] = useState<string | null>(null);
  const [autoOpen, setAutoOpen] = useState<"first" | string | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const addInputRef = useRef<HTMLInputElement>(null);
  const addVisionRef = useRef<HTMLInputElement>(null);

  /* ── 行内测试列状态（R4，sessionStorage 持久化） ── */
  const [testStatus, setTestStatus] = useState<Record<string, ProviderTestEntry>>(() => {
    try {
      const s = sessionStorage.getItem("iff.cloud.teststatus");
      return s ? (JSON.parse(s) as Record<string, ProviderTestEntry>) : {};
    } catch {
      return {};
    }
  });
  const saveTestStatus = useCallback((name: string, entry: ProviderTestEntry) => {
    setTestStatus((prev) => {
      const next = { ...prev, [name]: entry };
      try {
        sessionStorage.setItem("iff.cloud.teststatus", JSON.stringify(next));
      } catch { /* 存储禁用不致命 */ }
      return next;
    });
  }, []);

  /* ── 浮窗 / 确认 ── */
  const [attrsModal, setAttrsModal] = useState<{ provider: string; model: string } | null>(null);
  const [aliasModal, setAliasModal] = useState<{ provider: string; model: string } | null>(null);
  const [editModal, setEditModal] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{
    title: string;
    body: string;
    danger?: boolean;
    onOk: () => void | Promise<void>;
  } | null>(null);

  const providers = useMemo(() => providersQ.data?.providers ?? [], [providersQ.data]);

  /* 200 + body.error = 业务失败通道（legacy cloudLoadProviders fail() 同款） */
  const provError = providersQ.isError
    ? apiErrorMessage(providersQ.error)
    : providersQ.data?.error || null;

  /* 进入视图（tabRenderer / tab_active）→ 已有缓存才重取（legacy renderCloud
   * 同款重取；首次挂载由 enabled 翻转自然取数）。enabled 翻转已在途的取数
   * 不叠加 invalidate（staleTime 0 下重入恒有一次 mount 重取，effect 再
   * invalidate 即双发——legacy 每次进入只取一遍，评审 M1） */
  useEffect(() => {
    if (!active) return;
    for (const key of [["cloud-presets"], ["cloud-providers"]]) {
      if (qc.getQueryData(key) === undefined) continue;
      if (qc.getQueryState(key)?.fetchStatus === "fetching") continue;
      void qc.invalidateQueries({ queryKey: key });
    }
  }, [active, activeSeq, qc]);

  /* 刷新失败：策展面板不得带旧清单继续可写 → 收起清空（legacy fail() 同款） */
  useEffect(() => {
    if (provError) setOpenProvider(null);
  }, [provError]);

  const refreshProviders = useCallback(async () => {
    await qc.invalidateQueries({ queryKey: ["cloud-providers"] });
  }, [qc]);

  /* R3 自动展开：按刷新后的候选数据判定（发现响应的 cloud_models 是注册表
   * 计数 ≠ 候选数，不作门控——legacy _autoOpen 扫描同款） */
  useEffect(() => {
    if (!autoOpen || !providersQ.data) return;
    let target: string | null = null;
    if (autoOpen === "first") {
      target = (providersQ.data.providers ?? []).find((p) => (p.candidates ?? []).length > 0)?.name ?? null;
    } else {
      const p = (providersQ.data.providers ?? []).find((x) => x.name === autoOpen);
      target = p && (p.candidates ?? []).length > 0 ? p.name : null;
    }
    if (target) setOpenProvider(target);
    setAutoOpen(null);
  }, [autoOpen, providersQ.data]);

  const setBusyKey = useCallback((key: string, on: boolean) => {
    setBusy((b) => ({ ...b, [key]: on }));
  }, []);

  /* ── 发现（单个 / 全部；无论成败都刷新——review fix#2） ── */
  const runDiscover = useCallback(
    async (name?: string) => {
      const provider = name && String(name).trim() ? String(name).trim() : undefined;
      const busyKey = "provider-discover" + (provider ? `:${provider}` : "");
      setBusyKey(busyKey, true);
      try {
        const d = await cloudDiscover(provider);
        const n = d.cloud_models || 0;
        setAutoOpen(provider ?? "first");
        pushNote(
          "ok",
          provider
            ? `Provider ${provider} 发现完成${n ? ` · 可路由 ${n} 个模型` : ""} · 有候选则自动打开勾选面板`
            : `模型发现完成${n ? ` · 可路由 ${n} 个模型` : ""} · 有候选则自动打开勾选面板`,
        );
      } catch (e) {
        pushNote("error", `发现失败: ${apiErrorMessage(e)}`);
      } finally {
        setBusyKey(busyKey, false);
        await refreshProviders();
      }
    },
    [pushNote, refreshProviders, setBusyKey],
  );

  /* ── 重载配置 ── */
  const runReload = useCallback(async () => {
    setBusyKey("reload", true);
    try {
      const d = await cloudReload();
      pushNote("ok", `已重新加载: ${d.providers || 0} 个 provider, ${d.cloud_models || 0} 个可路由模型`);
      await refreshProviders();
    } catch (e) {
      pushNote("error", `重载失败: ${apiErrorMessage(e)}`);
    } finally {
      setBusyKey("reload", false);
    }
  }, [pushNote, refreshProviders, setBusyKey]);

  /* ── 预设：选择 / 取消 ── */
  const selectPreset = useCallback((p: CloudPreset) => {
    setSelectedPreset(p);
    setPresetKey("");
    setPresetGate({ ok: false, bar: { cls: "stale", text: TEST_STALE_PRESET } });
  }, []);

  const deselectPreset = useCallback(() => {
    setSelectedPreset(null);
    setPresetKey("");
    setPresetGate({ ok: false, bar: { cls: "stale", text: TEST_STALE_PRESET } });
  }, []);

  /* ── 预设测试（R1/R2 门禁；不带 probeModel——legacy preset-test 不读该输入） ── */
  const runPresetTest = useCallback(async () => {
    if (!selectedPreset) {
      pushNote("error", "请先选择预设");
      return;
    }
    const key = presetKey.trim();
    if (!key) {
      pushNote("error", "请填写 API Key");
      return;
    }
    const pp = selectedPreset;
    let protocol: "openai" | "anthropic";
    let base: string;
    if (pp.openai_base && !pp.anthropic_base) {
      protocol = "openai";
      base = pp.openai_base;
    } else if (!pp.openai_base && pp.anthropic_base) {
      protocol = "anthropic";
      base = pp.anthropic_base;
    } else if (pp.openai_base && pp.anthropic_base) {
      protocol = "openai";
      base = pp.openai_base;
    } else {
      pushNote("error", "该预设未配置 Base URL");
      return;
    }
    setPresetBusy(true);
    try {
      const r = await cloudTest({ base, key, protocol });
      setPresetGate({ ok: r.pass, bar: classifyCloudTest(r) });
    } finally {
      setPresetBusy(false);
    }
  }, [presetKey, pushNote, selectedPreset]);

  /* ── 预设添加：test-gate → POST → 发现 → 收起 ── */
  const addPreset = useCallback(async () => {
    if (!selectedPreset) {
      pushNote("error", "请先选择预设");
      return;
    }
    const apiKey = presetKey.trim();
    if (!apiKey) {
      pushNote("error", "请填写 API Key");
      return;
    }
    if (!presetGate.ok) {
      pushNote("error", "请先点「测试」验证连接与 Key，通过后方可添加");
      return;
    }
    const preset = selectedPreset;
    try {
      await addCloudProviderPreset(preset.id, apiKey);
      pushNote("ok", `Provider ${preset.display_name || preset.id} 已添加`);
      if (preset.discovery) {
        await runDiscover(preset.id);
      } else {
        await refreshProviders();
      }
      deselectPreset();
    } catch (e) {
      pushNote("error", `添加失败: ${apiErrorMessage(e)}`);
    }
  }, [deselectPreset, presetGate.ok, presetKey, pushNote, refreshProviders, runDiscover, selectedPreset]);

  /* ── 手动测试（base 优先级：ob&&!ab→openai/ob；!ob&&ab→anthropic/ab；both→openai/ob） ── */
  const runManualTest = useCallback(async () => {
    const ob = mOpenai.trim();
    const ab = mAnthropic.trim();
    let protocol: "openai" | "anthropic";
    let base: string;
    if (ob && !ab) {
      protocol = "openai";
      base = ob;
    } else if (!ob && ab) {
      protocol = "anthropic";
      base = ab;
    } else if (ob && ab) {
      protocol = "openai";
      base = ob;
    } else {
      pushNote("error", "请填写至少一个 Base URL");
      return;
    }
    const snapshot = { openai: mOpenai, anthropic: mAnthropic, key: mKey, probe: mProbe };
    setManualBusy(true);
    try {
      const r = await cloudTest({
        base,
        key: mKey.trim(),
        protocol,
        probeModel: mProbe.trim() || undefined,
      });
      // 块2 T5（§1.2 审视 364-400）：测试期间改了 URL/key，旧测试返回不得
      // 放行新输入——快照不符 → 结果作废（明确提示），门禁保持关闭。
      const cur = manualInputsRef.current;
      const changedNow = cur.openai !== snapshot.openai || cur.anthropic !== snapshot.anthropic
        || cur.key !== snapshot.key || cur.probe !== snapshot.probe;
      if (changedNow) {
        setManualGate({ ok: false, bar: { cls: "stale", text: "输入已变更，测试结果作废——请重新测试" } });
        return;
      }
      setManualGate({ ok: r.pass, bar: classifyCloudTest(r) });
    } finally {
      setManualBusy(false);
    }
  }, [mAnthropic, mKey, mOpenai, mProbe, pushNote]);

  /* ── 手动添加：test-gate → POST → 自动发现 → 清空复位 ── */
  const addManual = useCallback(async () => {
    const name = mName.trim();
    if (!name) {
      pushNote("error", "请填写 Provider 名称");
      return;
    }
    if (!mOpenai.trim() && !mAnthropic.trim()) {
      pushNote("error", "至少填写一个 Base URL");
      return;
    }
    if (!manualGate.ok) {
      pushNote("error", "请先测试连接并通过");
      return;
    }
    setManualBusy(true);
    try {
      await addCloudProviderManual({
        name,
        api_key: mKey.trim(),
        openai_base: mOpenai.trim(),
        anthropic_base: mAnthropic.trim(),
      });
      pushNote("ok", `Provider ${name} 已添加`);
      await runDiscover(name);
      setMName("");
      setMKey("");
      setMOpenai("");
      setMAnthropic("");
      setMProbe("");
      setManualGate({ ok: false, bar: { cls: "stale", text: TEST_STALE_MANUAL } });
    } catch (e) {
      pushNote("error", `添加失败: ${apiErrorMessage(e)}`);
    } finally {
      setManualBusy(false);
    }
  }, [manualGate.ok, mAnthropic, mKey, mName, mOpenai, pushNote, runDiscover]);

  /* R1/R2 失效规则：已通过的测试，任一字段变更 → 门禁重置 + 结果条提示（纯更新） */
  const invalidateManualGate = useCallback(() => {
    setManualGate((g) =>
      g.ok ? { ok: false, bar: { cls: "stale", text: "配置已变更，请重新测试" } } : g,
    );
  }, []);

  /* ── 行内测试（服务端已存 key，前端不传/不回显） ── */
  const runProviderTest = useCallback(
    async (p: CloudProvider) => {
      if (!p.openai_base && !p.anthropic_base) {
        pushNote("error", "该 Provider 未配置 Base URL");
        return;
      }
      const name = p.name;
      setBusyKey(`provider-test:${name}`, true);
      try {
        const d = await providerTest(name);
        const entry = summarizeProviderTest(d);
        // 块3 T6a（S3）：徽标绑发起时的配置指纹（改配置后旧结论不沿用）
        saveTestStatus(name, { ...entry, fingerprint: p.config_fingerprint });
        if (!d.key_set) pushNote("warn", "Key 未设置 — 本次测试未带鉴权");
        pushNote("ok", `Provider ${name} 测试${entry.pass ? "通过" : "未通过"}`);
        await refreshProviders();
      } catch (e) {
        pushNote("error", `测试失败: ${apiErrorMessage(e)}`);
      } finally {
        setBusyKey(`provider-test:${name}`, false);
      }
    },
    [pushNote, refreshProviders, saveTestStatus, setBusyKey],
  );

  /* ── 策展动作 ── */
  const toggleModel = useCallback(
    async (provider: string, model: string, checked: boolean) => {
      try {
        const r = await postProviderModels(provider, checked ? "enable" : "disable", model);
        if (!r.ok || !r.data || r.data.error) {
          pushNote("error", `操作失败 · ${(r.data?.error as string) || `HTTP ${r.status}`}`);
          return;
        }
        pushNote("ok", checked ? `${model} 已加入可路由` : `${model} 已隐藏`);
        await refreshProviders();
      } catch (e) {
        pushNote("error", `操作失败: ${apiErrorMessage(e)}`);
      }
    },
    [pushNote, refreshProviders],
  );

  const addModel = useCallback(
    async (provider: string) => {
      const model = (addInputRef.current?.value ?? "").trim();
      if (!model) {
        pushNote("error", "请填写模型名");
        return;
      }
      const caps: Record<string, unknown> = {};
      if (addVisionRef.current?.checked) caps.supports_vision = true;
      try {
        const r = await postProviderModels(provider, "add", model, caps);
        if (!r.ok || !r.data || r.data.error) {
          pushNote("error", `添加失败 · ${(r.data?.error as string) || `HTTP ${r.status}`}`);
          return;
        }
        pushNote("ok", `${model} 已添加（恒可路由${caps.supports_vision ? " · 视觉" : ""}）`);
        if (addInputRef.current) addInputRef.current.value = "";
        if (addVisionRef.current) addVisionRef.current.checked = false;
        await refreshProviders();
      } catch (e) {
        pushNote("error", `添加失败: ${apiErrorMessage(e)}`);
      }
    },
    [pushNote, refreshProviders],
  );

  const tagModel = useCallback(
    async (provider: string, model: string, cap: string, nextVal: boolean) => {
      if (!provider || !model || !cap) {
        pushNote("error", "缺少打标参数");
        return;
      }
      try {
        const r = await postProviderModels(provider, "tag", model, { [cap]: nextVal });
        if (!r.ok || !r.data || r.data.error) {
          pushNote("error", `打标失败 · ${(r.data?.error as string) || `HTTP ${r.status}`}`);
          return;
        }
        pushNote(
          "ok",
          `${model}「${cap === "supports_vision" ? "视觉" : cap}」` +
            (nextVal ? "已声明 — 带图请求可路由到该模型" : "已解除声明（回未声明 — 不再接带图请求）"),
        );
        await refreshProviders();
      } catch (e) {
        pushNote("error", `打标失败: ${apiErrorMessage(e)}`);
      }
    },
    [pushNote, refreshProviders],
  );

  const removeModel = useCallback(
    (provider: string, model: string) => {
      if (!provider || !model) {
        pushNote("error", "缺少模型名称");
        return;
      }
      setConfirm({
        title: "移除模型",
        body: `从 "已声明" 移除 "${model}"？它将不再可路由。`,
        danger: true,
        onOk: async () => {
          try {
            const r = await postProviderModels(provider, "remove", model);
            if (!r.ok || !r.data || r.data.error) {
              pushNote("error", `移除失败 · ${(r.data?.error as string) || `HTTP ${r.status}`}`);
              return;
            }
            pushNote("ok", `${model} 已移除`);
            await refreshProviders();
          } catch (e) {
            pushNote("error", `移除失败: ${apiErrorMessage(e)}`);
          }
        },
      });
    },
    [pushNote, refreshProviders],
  );

  const deleteProviderAction = useCallback(
    (name: string) => {
      if (!name) {
        pushNote("error", "缺少 Provider 名称");
        return;
      }
      setConfirm({
        title: "删除 Provider",
        body: `确定删除 Provider "${name}"？其发现的模型将一并移除。`,
        danger: true,
        onOk: async () => {
          setBusyKey(`provider-delete:${name}`, true);
          try {
            await deleteCloudProvider(name);
            pushNote("ok", `Provider ${name} 已删除`);
            if (openProvider === name) setOpenProvider(null);
            await refreshProviders();
          } catch (e) {
            pushNote("error", `删除失败: ${apiErrorMessage(e)}`);
          } finally {
            setBusyKey(`provider-delete:${name}`, false);
          }
        },
      });
    },
    [openProvider, pushNote, refreshProviders, setBusyKey],
  );

  const copyAlias = useCallback(
    async (text: string) => {
      try {
        await navigator.clipboard.writeText(text);
        pushNote("ok", `已复制调用名：${text}`);
      } catch {
        pushNote("error", `复制失败，请手动复制：${text}`);
      }
    },
    [pushNote],
  );

  const findProvider = useCallback(
    (name: string | null) => (name ? providers.find((p) => p.name === name) ?? null : null),
    [providers],
  );

  const openP = findProvider(openProvider);

  const skel = providersQ.isLoading && !providersQ.data;

  return (
    <>
      {notes.map((n) => (
        <div key={n.id} className={`af-cloud-note af-cloud-note--${n.kind}`} role="status">
          {n.text}
        </div>
      ))}

      {/* ── Provider 表卡 ── */}
      <div className="if-card" id="cpProvCard">
        <div className="if-card-hdr">
          <span className="if-card-title">云端厂商</span>
          <span className="if-card-sub">已配置厂商与发现模型</span>
          <div className="cp-card-tools">
            <button
              type="button"
              className="btn btn-sec btn-sm"
              disabled={busy["provider-discover"] === true}
              onClick={() => void runDiscover()}
            >
              发现全部
            </button>
            <button
              type="button"
              className="btn btn-sec btn-sm"
              disabled={busy["reload"] === true}
              onClick={() => void runReload()}
            >
              重载配置
            </button>
          </div>
        </div>
        <div className="if-card-body">
          <div className="cp-table-wrap">
            <table className="if-table" id="provTable">
              <thead>
                <tr>
                  <th>名称</th>
                  <th>状态</th>
                  <th>协议</th>
                  <th className="num">可路由</th>
                  <th>Key 状态</th>
                  <th>测试</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody id="provTbody">
                {skel ? (
                  [0, 1, 2].map((i) => (
                    <tr className="cp-skel" key={i}>
                      <td colSpan={7}>
                        <div className="skeleton"><div className="skeleton-row" /></div>
                      </td>
                    </tr>
                  ))
                ) : provError ? (
                  <tr className="cp-row-loading">
                    <td colSpan={7}>
                      <div className="if-empty">加载失败 · {provError}</div>
                    </td>
                  </tr>
                ) : !providers.length ? (
                  <tr className="cp-row-loading">
                    <td colSpan={7}>
                      <div className="if-empty">暂无 Provider — 使用预设或手动配置添加</div>
                    </td>
                  </tr>
                ) : (
                  providers.map((p) => (
                    <ProviderRow
                      key={p.name}
                      p={p}
                      testEntry={testStatus[p.name]}
                      open={openProvider === p.name}
                      busy={busy}
                      onModels={(name) => setOpenProvider((cur) => (cur === name ? null : name))}
                      onTest={() => void runProviderTest(p)}
                      onDiscover={() => void runDiscover(p.name)}
                      onEdit={() => setEditModal(p.name)}
                      onDelete={() => deleteProviderAction(p.name)}
                    />
                  ))
                )}
              </tbody>
            </table>
          </div>
          {/* 不放在七列表格内：策展内容不应继承表格的固有宽度 */}
          <div id="cpModelPanel" hidden={!openP}>
            {openP && (
              <CurationPanel
                p={openP}
                busy={busy}
                onToggle={toggleModel}
                onAdd={addModel}
                onTag={tagModel}
                onRemove={removeModel}
                onRefresh={(name) => void runDiscover(name)}
                onAttrs={(provider, model) => setAttrsModal({ provider, model })}
                onAlias={(provider, model) => setAliasModal({ provider, model })}
                onCopyAlias={(t) => void copyAlias(t)}
                onClose={() => setOpenProvider(null)}
                addInputRef={addInputRef}
                addVisionRef={addVisionRef}
              />
            )}
          </div>
        </div>
      </div>

      {/* ── 添加厂商（预设 / 手动） ── */}
      <details className="cp-add-options" id="cpAddOptions">
        <summary>添加厂商</summary>
        <div className="if-card" id="cpPresetCard">
          <div className="if-card-hdr">
            <span className="if-card-title">预设厂商</span>
            <span className="if-card-sub">选择预设后测试连接</span>
          </div>
          <div className="if-card-body">
            <div className="cp-grid" id="presetGrid">
              {presetsQ.isLoading && !presetsQ.data ? (
                <div className="skeleton">
                  <div className="skeleton-row" />
                  <div className="skeleton-row" />
                  <div className="skeleton-row" />
                </div>
              ) : presetsQ.isError ? (
                <div className="if-empty">加载失败 · {apiErrorMessage(presetsQ.error)}</div>
              ) : !(presetsQ.data ?? []).length ? (
                <div className="if-empty">无预设 — 用下方手动配置添加 Provider</div>
              ) : (
                (presetsQ.data ?? []).map((p) => {
                  const sel = selectedPreset?.id === p.id;
                  const proto: string[] = [];
                  if (p.openai_base) proto.push("OpenAI");
                  if (p.anthropic_base) proto.push("Anthropic");
                  let meta = proto.join(" · ");
                  if (p.model_count != null) meta += (meta ? " · " : "") + `${p.model_count} 模型`;
                  return (
                    <div
                      key={p.id}
                      className={`cp-preset${sel ? " selected" : ""}`}
                      role="button"
                      tabIndex={0}
                      aria-pressed={sel ? "true" : "false"}
                      data-preset={p.id}
                      onClick={() => (sel ? deselectPreset() : selectPreset(p))}
                      onKeyDown={(ev) => {
                        if (ev.key !== "Enter" && ev.key !== " ") return;
                        ev.preventDefault();
                        if (sel) deselectPreset();
                        else selectPreset(p);
                      }}
                    >
                      <span className="cp-mono" aria-hidden="true">{monogram(p.display_name)}</span>
                      <span className="cp-preset-body">
                        <span className="cp-preset-name">{p.display_name}</span>
                        <span className="cp-preset-meta">{meta}</span>
                      </span>
                    </div>
                  );
                })
              )}
            </div>
            {selectedPreset && (
              <div className="cp-preset-form" id="presetForm">
                <div className="cp-form-row">
                  <span className="cp-form-label">已选预设</span>
                  <span className="cp-form-value">{selectedPreset.display_name || selectedPreset.id}</span>
                </div>
                <div className="if-form-row">
                  <label className="if-field-label" htmlFor="cpPresetApiKey">API Key</label>
                  <input
                    className="if-field-input mono"
                    id="cpPresetApiKey"
                    type="password"
                    placeholder="填入后保存"
                    autoComplete="off"
                    spellCheck={false}
                    aria-describedby="cpPresetTestResult"
                    value={presetKey}
                    onChange={(ev) => {
                      setPresetKey(ev.target.value);
                      setPresetGate((g) =>
                        g.ok ? { ok: false, bar: { cls: "stale", text: "配置已变更，请重新测试" } } : g,
                      );
                    }}
                  />
                  <p className="if-field-hint" id="presetEnvHint">
                    {`Key 将存为 ${selectedPreset.env_var || `IFF_${selectedPreset.id.toUpperCase().replace(/-/g, "_")}_KEY`}，写入 ~/.inferfabric/secrets.env`}
                  </p>
                  <TestResultBar id="cpPresetTestResult" bar={presetGate.bar} />
                </div>
                <div className="cp-form-actions">
                  <button type="button" className="btn btn-sec btn-sm" onClick={deselectPreset}>
                    取消
                  </button>
                  <button
                    type="button"
                    className="btn btn-sec btn-sm"
                    disabled={presetBusy}
                    onClick={() => void runPresetTest()}
                  >
                    测试
                  </button>
                  <button
                    type="button"
                    className="btn btn-pri btn-sm"
                    disabled={!presetGate.ok || presetBusy}
                    title={presetGate.ok ? undefined : "请先测试并通过"}
                    onClick={() => void addPreset()}
                  >
                    添加 Provider
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="if-card" id="cpManualCard">
          <div className="if-card-hdr">
            <span className="if-card-title">手动配置厂商</span>
            <span className="if-card-sub">自定义 / 中转站</span>
          </div>
          <div className="if-card-body">
            <div className="if-form-row">
              <label className="if-field-label" htmlFor="cpName">Provider 名称</label>
              <input
                className="if-field-input mono"
                id="cpName"
                type="text"
                placeholder="如 my-relay"
                autoComplete="off"
                spellCheck={false}
                value={mName}
                onChange={(ev) => { setMName(ev.target.value); invalidateManualGate(); }}
              />
            </div>
            <div className="if-form-row">
              <label className="if-field-label" htmlFor="cpApiKey">API Key</label>
              <input
                className="if-field-input mono"
                id="cpApiKey"
                type="password"
                placeholder="留空则仅引用 ENV 变量"
                autoComplete="off"
                spellCheck={false}
                value={mKey}
                onChange={(ev) => { setMKey(ev.target.value); invalidateManualGate(); }}
              />
              <p className="if-field-hint">留空表示引用环境变量（形如 IFF_MY_RELAY_KEY）。</p>
            </div>
            <div className="if-form-row">
              <label className="if-field-label" htmlFor="cpOpenaiBase">OpenAI Base URL</label>
              <input
                className="if-field-input mono"
                id="cpOpenaiBase"
                type="text"
                placeholder="https://…/v1"
                autoComplete="off"
                spellCheck={false}
                aria-describedby="cpManualTestResult"
                value={mOpenai}
                onChange={(ev) => { setMOpenai(ev.target.value); invalidateManualGate(); }}
              />
            </div>
            <div className="if-form-row">
              <label className="if-field-label" htmlFor="cpAnthropicBase">Anthropic Base URL</label>
              <input
                className="if-field-input mono"
                id="cpAnthropicBase"
                type="text"
                placeholder="https://…"
                autoComplete="off"
                spellCheck={false}
                aria-describedby="cpManualTestResult"
                value={mAnthropic}
                onChange={(ev) => { setMAnthropic(ev.target.value); invalidateManualGate(); }}
              />
              <TestResultBar id="cpManualTestResult" bar={manualGate.bar} />
            </div>
            <div className="if-form-row">
              <label className="if-field-label" htmlFor="cpProbeModel">探测模型</label>
              <input
                className="if-field-input mono"
                id="cpProbeModel"
                type="text"
                placeholder="可选，如 m-x1"
                autoComplete="off"
                spellCheck={false}
                value={mProbe}
                onChange={(ev) => { setMProbe(ev.target.value); invalidateManualGate(); }}
              />
              <p className="if-field-hint">留空仅校验连接；填写后发 1-token 真实生成，验证该模型确实可用。</p>
            </div>
          </div>
          <div className="if-card-actions">
            <button
              type="button"
              className="btn btn-sec btn-sm"
              disabled={manualBusy}
              onClick={() => void runManualTest()}
            >
              测试连接
            </button>
            <button
              type="button"
              className="btn btn-pri btn-sm"
              disabled={!manualGate.ok || manualBusy}
              title={manualGate.ok ? undefined : "请先测试连接并通过"}
              onClick={() => void addManual()}
            >
              添加 Provider
            </button>
          </div>
        </div>
      </details>

      {attrsModal && (
        <AttrsModal
          provider={attrsModal.provider}
          model={attrsModal.model}
          spec={findSpec(providers, attrsModal.provider, attrsModal.model)}
          onClose={() => setAttrsModal(null)}
          onSaved={(msg) => pushNote("ok", msg)}
          onFail={(msg) => pushNote("error", msg)}
          onInfo={(msg) => pushNote("info", msg)}
          onRefresh={refreshProviders}
        />
      )}
      {aliasModal && (
        <AliasModal
          provider={aliasModal.provider}
          model={aliasModal.model}
          current={(() => {
            const p = findProvider(aliasModal.provider);
            return p ? aliasOf(p, aliasModal.model) : "";
          })()}
          fingerprint={findProvider(aliasModal.provider)?.config_fingerprint || ""}
          onClose={() => setAliasModal(null)}
          onNote={pushNote}
          onConflict={refreshProviders}
        />
      )}
      {editModal && (
        <EditModal
          p={findProvider(editModal)}
          onClose={() => setEditModal(null)}
          onNote={pushNote}
          onConflict={refreshProviders}
          setBusyKey={setBusyKey}
          busy={busy}
        />
      )}
      {confirm && (
        <ConfirmModal
          title={confirm.title}
          body={confirm.body}
          danger={confirm.danger}
          onCancel={() => setConfirm(null)}
          onOk={async () => {
            setConfirm(null);
            await confirm.onOk();
          }}
        />
      )}
    </>
  );
}

/* ── 测试结果条（ok/warn/fail/stale：图标 + 文本双编码） ── */
function TestResultBar({ id, bar }: { id: string; bar: TestBar }) {
  return (
    <div className={`cp-test-result ${bar.cls}`} id={id} role="status">
      {bar.cls === "ok" && icon("check")}
      {bar.cls === "warn" && icon("alert")}
      {bar.cls === "fail" && icon("xmark")}
      {bar.text}
    </div>
  );
}

/* ── Provider 表行（7 列保真） ── */
function ProviderRow(props: {
  p: CloudProvider;
  testEntry?: ProviderTestEntry;
  open: boolean;
  busy: Record<string, boolean>;
  onModels: (name: string) => void;
  onTest: () => void;
  onDiscover: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { p, testEntry, open, busy } = props;
  const stOn = !!p.enabled;
  const oi = !!p.openai_base;
  const ai = !!p.anthropic_base;
  const canTest = oi || ai;
  // 块3 T6a（S3）：指纹不符/缺失（升级前存量）→ 旧徽标失效（fail-closed）
  const tst = inlineTestEntryValid(testEntry, p.config_fingerprint) ? testEntry : undefined;
  const name = p.name;
  return (
    <tr>
      <td>
        <div className="cp-cell">
          <span className="cp-name-txt">{name}</span>
          {p.display_name ? <span className="cp-sub">{p.display_name}</span> : null}
          {p.preset_id ? <span className="cp-sub">预设 {p.preset_id}</span> : null}
        </div>
      </td>
      <td>
        {stOn ? (
          <span className="cp-st on">{icon("check")}已启用</span>
        ) : (
          <span className="cp-st off">{icon("xmark")}已禁用</span>
        )}
      </td>
      <td>
        <span className="cp-chips">
          <span className={`cp-chip ${oi ? "on" : "off"}`}>{icon(oi ? "check" : "xmark")}OpenAI</span>
          <span className={`cp-chip ${ai ? "on" : "off"}`}>{icon(ai ? "check" : "xmark")}Anthropic</span>
        </span>
      </td>
      <td className="num">
        <div className="cp-cell">
          <span className="cp-num mono">{fmtNum(p.routable_count || 0)}</span>
          {p.discovery_enabled ? (
            <span className="cp-sub">候选 {fmtNum((p.candidates ?? []).length)}</span>
          ) : (
            <span className="cp-sub">发现关闭</span>
          )}
        </div>
      </td>
      <td>
        <div className="cp-cell">
          <span className={`cp-key ${p.key_env_set ? "on" : "off"}`}>
            {icon("key")}
            {p.key_env_set ? "已设置" : "未设置"}
          </span>
          {p.key_env_var ? <span className="cp-sub">{p.key_env_var}</span> : null}
        </div>
      </td>
      <td>
        {!tst ? (
          <div className="cp-cell"><span className="cp-test untested">· 未测试</span></div>
        ) : tst.warn ? (
          <div className="cp-cell">
            <span className="cp-test warn">{icon("alert")}警告</span>
            {tst.msg ? <span className="cp-sub">{tst.msg}</span> : null}
            {tst.ts ? <span className="cp-sub">{fmtTime(tst.ts)}</span> : null}
          </div>
        ) : tst.pass ? (
          <div className="cp-cell">
            <span className="cp-test ok">{icon("check")}通过</span>
            {tst.ts ? <span className="cp-sub">{fmtTime(tst.ts)}</span> : null}
          </div>
        ) : (
          <div className="cp-cell">
            <span className="cp-test fail">{icon("xmark")}失败</span>
            {tst.msg ? <span className="cp-sub">{tst.msg}</span> : null}
            {tst.ts ? <span className="cp-sub">{fmtTime(tst.ts)}</span> : null}
          </div>
        )}
      </td>
      <td>
        <div className="cp-ops">
          <button
            type="button"
            className="btn btn-sec btn-sm"
            disabled={!canTest || busy[`provider-test:${name}`] === true}
            title={canTest ? undefined : "该 Provider 无 Base URL"}
            onClick={props.onTest}
          >
            测试
          </button>
          <button
            type="button"
            className="btn btn-sec btn-sm"
            disabled={busy[`provider-discover:${name}`] === true}
            onClick={props.onDiscover}
          >
            发现
          </button>
          <button
            type="button"
            className="btn btn-sec btn-sm"
            data-provider={name}
            aria-controls="cpModelPanel"
            aria-expanded={open ? "true" : "false"}
            onClick={() => props.onModels(name)}
          >
            模型
          </button>
          <button type="button" className="btn btn-sec btn-sm" onClick={props.onEdit}>
            编辑
          </button>
          <button
            type="button"
            className="btn btn-danger btn-sm"
            disabled={busy[`provider-delete:${name}`] === true}
            onClick={props.onDelete}
          >
            删除
          </button>
        </div>
      </td>
    </tr>
  );
}

/* ── 能力打标 chip（7.9.0：唯一能力 = 视觉声明） ── */
function VisionChip(props: {
  provider: string;
  model: string;
  state: boolean | null | undefined;
  onTag: (provider: string, model: string, cap: string, nextVal: boolean) => void | Promise<void>;
}) {
  const on = props.state === true; // false（遗留显式排除）与 null 同态 = 未声明
  return (
    <button
      type="button"
      className={`cpm-cap-chip${on ? " on" : ""}`}
      data-provider={props.provider}
      data-model={props.model}
      data-cap="supports_vision"
      data-val={on ? "1" : "0"}
      aria-pressed={on ? "true" : "false"}
      title={
        on
          ? "已声明「视觉」— 该模型能看图，进池候选自动带视觉；点击解除（回未声明）"
          : "未声明视觉 — 该模型不接带图请求；点击声明「视觉」"
      }
      onClick={() => void props.onTag(props.provider, props.model, "supports_vision", !on)}
    >
      视觉
    </button>
  );
}

/* ── 行内策展面板（表格外全宽，一次只开一个） ── */
function CurationPanel(props: {
  p: CloudProvider;
  busy: Record<string, boolean>;
  onToggle: (provider: string, model: string, checked: boolean) => void | Promise<void>;
  onAdd: (provider: string) => void | Promise<void>;
  onTag: (provider: string, model: string, cap: string, nextVal: boolean) => void | Promise<void>;
  onRemove: (provider: string, model: string) => void;
  onRefresh: (provider: string) => void;
  onAttrs: (provider: string, model: string) => void;
  onAlias: (provider: string, model: string) => void;
  onCopyAlias: (text: string) => void;
  onClose: () => void;
  addInputRef: RefObject<HTMLInputElement | null>;
  addVisionRef: RefObject<HTMLInputElement | null>;
}) {
  const { p } = props;
  const cands = p.candidates ?? [];
  const specs = p.model_specs ?? [];
  const rcaps = p.routable_caps ?? {};
  const titleRef = useRef<HTMLSpanElement>(null);
  /* 打开即聚焦面板标题（legacy renderModelPanel 同款焦点管理） */
  useEffect(() => {
    titleRef.current?.focus();
  }, []);

  const enableSet: Record<string, boolean> = Object.create(null);
  for (const m of p.enabled_models ?? []) enableSet[m] = true;

  const aliasByModel: Record<string, string> = {};
  for (const a of Object.keys(p.aliases ?? {})) aliasByModel[p.aliases![a]!] = a;

  const aliasEntry = (mid: string) => (
    <>
      {aliasByModel[mid] ? (
        <>
          <span
            className="cpm-alias-badge mono"
            title="调用别名 — 客户端 model 传此名精确命中该模型（目标不可用时不回退）"
          >
            {aliasByModel[mid]}
          </span>
          <button
            type="button"
            className="btn btn-sec btn-xs"
            title="复制调用名（客户端 model 字段值）"
            onClick={() => props.onCopyAlias(aliasByModel[mid]!)}
          >
            复制
          </button>
        </>
      ) : null}
      <button
        type="button"
        className="btn btn-sec btn-xs"
        title="设置/修改/移除调用别名"
        onClick={() => props.onAlias(p.name, mid)}
      >
        别名
      </button>
    </>
  );

  const availabilityChips = (
    <>
      {p.openai_base ? <span className="cp-chip on">{icon("check")}OpenAI</span> : null}
      {p.anthropic_base ? <span className="cp-chip on">{icon("check")}Anthropic</span> : null}
    </>
  );

  let candHtml: ReactElement;
  if (!p.discovery_enabled) {
    candHtml = (
      <div className="if-empty">
        该 Provider 发现已关闭 — 在上方「发现」手动拉取候选，或直接用右栏手填模型名
      </div>
    );
  } else if (!cands.length) {
    candHtml = (
      <div className="if-empty">
        该厂商未提供 /models 列表（或上游未返回模型）— 在下方「已声明」添加模型名（恒可路由）
      </div>
    );
  } else {
    candHtml = (
      <>
        {cands.map((mid) => {
          const checked = Object.prototype.hasOwnProperty.call(enableSet, mid);
          const routable = !!rcaps[mid];
          return (
            <div className="cpm-item" key={mid}>
              <label className="cpm-identity">
                {/* 非受控 + key 携带服务端真值：点击即时生效（POST 在途不
                    回滚）；重取后服务端翻转才重挂载复位——legacy 每次重建
                    innerHTML 的「重取即对齐服务端」语义（评审 I1） */}
                <input
                  key={`${mid}:${checked ? "1" : "0"}`}
                  type="checkbox"
                  className="cpm-check"
                  defaultChecked={checked}
                  aria-label={mid}
                  onChange={(ev) => void props.onToggle(p.name, mid, ev.target.checked)}
                />
                <span className="cpm-id mono">{mid}</span>
              </label>
              {routable ? (
                <div className="cpm-ops">
                  <span className="cpm-cap-chips">
                    <VisionChip provider={p.name} model={mid} state={rcaps[mid]?.supports_vision} onTag={props.onTag} />
                  </span>
                  <button
                    type="button"
                    className="btn btn-sec btn-xs"
                    title="编辑模型属性（上下文 / 输出上限 / 价格 / 视觉声明）"
                    onClick={() => props.onAttrs(p.name, mid)}
                  >
                    属性
                  </button>
                  {aliasEntry(mid)}
                </div>
              ) : null}
            </div>
          );
        })}
      </>
    );
  }

  const specHtml = specs.length ? (
    <>
      {specs.map((s) => (
        <div className="cpm-item" key={s.id}>
          <span className="cpm-id mono">{s.id}</span>
          <div className="cpm-ops">
            <span className="cpm-src">{s.manual ? "手填" : "配置声明"}</span>
            <span className="cpm-cap-chips">
              <VisionChip provider={p.name} model={s.id} state={s.supports_vision} onTag={props.onTag} />
            </span>
            <button type="button" className="btn btn-sec btn-xs" onClick={() => props.onAttrs(p.name, s.id)}>
              属性
            </button>
            {aliasEntry(s.id)}
            <button type="button" className="btn btn-danger btn-xs" onClick={() => props.onRemove(p.name, s.id)}>
              移除
            </button>
          </div>
        </div>
      ))}
    </>
  ) : (
    <div className="if-empty">没有已声明模型 — 手动添加的模型名在这里列出，恒可路由</div>
  );

  return (
    <div className="cpm" data-provider={p.name}>
      <div className="cpm-hdr">
        <span className="cpm-title" tabIndex={-1} ref={titleRef}>模型管理：{p.name}</span>
        <span className="cpm-status">
          可路由 <b className="num">{fmtNum(p.routable_count || 0)}</b>
          {" · 候选 "}
          <b className="num">{fmtNum(cands.length)}</b>
        </span>
        {p.discovery_enabled ? (
          <button
            type="button"
            className="btn btn-sec btn-sm"
            disabled={props.busy[`provider-discover:${p.name}`] === true}
            onClick={() => props.onRefresh(p.name)}
          >
            刷新发现
          </button>
        ) : null}
        <button type="button" className="btn btn-sec btn-sm" onClick={props.onClose}>
          关闭
        </button>
      </div>
      <div className="cpm-cols">
        <section className="cpm-sec">
          <div className="cpm-sec-hdr">
            发现候选 <span className="cpm-hint">勾选后可路由</span>
            <span className="cp-chips cpm-chips">{availabilityChips}</span>
          </div>
          <div className="cpm-list">{candHtml}</div>
        </section>
        <section className="cpm-sec">
          <div className="cpm-sec-hdr">
            已声明 <span className="cpm-hint">手动添加 / 预设模型，恒可路由</span>
          </div>
          <div className="cpm-list">{specHtml}</div>
          <div className="cpm-add">
            <input
              type="text"
              className="if-field-input mono cpm-add-input"
              placeholder="模型名，如 my-model"
              autoComplete="off"
              spellCheck={false}
              ref={props.addInputRef}
              aria-label="添加模型名"
            />
            <label
              className="cpm-cap"
              title="声明该模型支持图像输入 — 7.9.0 视觉声明通道：点亮即带图请求可路由（可在模型管理中随时改）"
            >
              <input type="checkbox" className="cpm-cap-vision" ref={props.addVisionRef} />
              <span>视觉</span>
            </label>
            <button type="button" className="btn btn-pri btn-sm" onClick={() => void props.onAdd(p.name)}>
              添加
            </button>
          </div>
        </section>
      </div>
      <div className="cpm-foot">路由只认「已启用」 — 未勾选的候选按未知模型返回 404，不静默兜底</div>
    </div>
  );
}

/* ── 浮窗骨架：Escape / 遮罩点击关闭（hashchange 由岛入口统一接管） ── */
function useModalEscape(onClose: () => void) {
  useEffect(() => {
    const onKey = (ev: globalThis.KeyboardEvent) => {
      if (ev.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
}

/* ── 属性浮窗（M2-T4）：tag 动作只发变更字段 ── */
const ATTRS_INT_KEYS = ["context_window", "max_output_tokens"] as const;
const ATTRS_PRICE_KEYS = ["price_input", "price_output", "price_cache_hit"] as const;
const ATTRS_LABELS: Record<string, string> = {
  context_window: "上下文窗口（tokens，整数）",
  max_output_tokens: "最大输出 tokens（整数）",
  price_input: "输入价格（/M tokens）",
  price_output: "输出价格（/M tokens）",
  price_cache_hit: "缓存命中价格（/M tokens）",
};

function findSpec(providers: CloudProvider[], providerName: string, mid: string): CloudModelSpec | null {
  for (const p of providers) {
    if (p.name !== providerName) continue;
    for (const s of p.model_specs ?? []) {
      if (s.id === mid) return s;
    }
    break;
  }
  return null;
}

function AttrsModal(props: {
  provider: string;
  model: string;
  spec: CloudModelSpec | null;
  onClose: () => void;
  onSaved: (msg: string) => void;
  onFail: (msg: string) => void;
  onInfo: (msg: string) => void;
  onRefresh: () => Promise<void>;
}) {
  const { spec } = props;
  useModalEscape(props.onClose);
  const [err, setErr] = useState("");
  const [vision, setVision] = useState(spec?.supports_vision === true);
  const [values, setValues] = useState<Record<string, string>>(() => {
    const v: Record<string, string> = {};
    for (const k of [...ATTRS_INT_KEYS, ...ATTRS_PRICE_KEYS]) {
      const raw = spec ? spec[k] : null;
      v[k] = raw == null ? "" : String(raw);
    }
    return v;
  });

  const save = async () => {
    const changes: Record<string, unknown> = {};
    const origVision = spec ? spec.supports_vision === true : false;
    if (vision !== origVision) changes.supports_vision = vision;
    for (const k of [...ATTRS_INT_KEYS, ...ATTRS_PRICE_KEYS]) {
      const raw = (values[k] ?? "").trim();
      const orig = spec ? spec[k] : null;
      if (raw === "") {
        if (orig != null) changes[k] = null; // 显式清除（原值存在 + 输入清空）
        continue;
      }
      const num = Number(raw);
      const isInt = (ATTRS_INT_KEYS as readonly string[]).includes(k);
      if (isInt ? !Number.isInteger(num) : !Number.isFinite(num)) {
        setErr(`${ATTRS_LABELS[k]}：请输入合法${isInt ? "整数" : "数字"}`);
        return;
      }
      if (orig != null && num === orig) continue; // 未变更不提交
      changes[k] = num;
    }
    if (!Object.keys(changes).length) {
      props.onClose();
      props.onInfo("无变更 — 未发送请求");
      return;
    }
    try {
      const r = await postProviderModels(props.provider, "tag", props.model, changes);
      if (!r.ok || !r.data || r.data.error) {
        setErr(`保存失败：${(r.data?.error as string) || `HTTP ${r.status}`} — 输入已保留，可更正后重试`);
        return; // 浮窗保持打开、输入不动；不宣称保存成功
      }
      props.onClose();
      props.onSaved(`${props.model} 属性已保存`);
      await props.onRefresh();
    } catch (e) {
      setErr(`保存失败：${apiErrorMessage(e)} — 输入已保留，可更正后重试`);
    }
  };

  return (
    <div
      className="if-modal-backdrop"
      onClick={(ev) => {
        if (ev.target === ev.currentTarget) props.onClose();
      }}
    >
      <div className="if-modal" role="dialog" aria-modal="true" aria-label="模型属性">
        <div className="if-modal-title">模型属性 — {props.model}</div>
        <div className="if-modal-body">
          <p className="if-field-hint">
            留空且原值存在 = 保存时清除该属性；0 按数字 0 保存。只提交有变更的字段，其余保留。
          </p>
          <label className="cpm-cap">
            <input type="checkbox" checked={vision} onChange={(ev) => setVision(ev.target.checked)} />
            <span> 视觉（supports_vision）</span>
          </label>
          {spec?.supports_vision === false ? (
            <p className="if-field-hint">该模型有显式排除约束（手编 YAML 设置）— 不改动则保留</p>
          ) : null}
          {[...ATTRS_INT_KEYS, ...ATTRS_PRICE_KEYS].map((k) => (
            <div className="if-form-row" key={k}>
              <label className="if-field-label" htmlFor={`cpAttrs-${k}`}>{ATTRS_LABELS[k]}</label>
              <input
                className="if-field-input mono"
                id={`cpAttrs-${k}`}
                type="text"
                inputMode="decimal"
                autoComplete="off"
                spellCheck={false}
                value={values[k] ?? ""}
                onChange={(ev) => setValues((v) => ({ ...v, [k]: ev.target.value }))}
              />
            </div>
          ))}
          {err ? <p className="if-field-hint">{err}</p> : null}
        </div>
        <div className="if-modal-actions">
          <button type="button" className="btn btn-sec" onClick={props.onClose}>
            取消
          </button>
          <button type="button" className="btn btn-pri" onClick={() => void save()}>
            保存
          </button>
        </div>
      </div>
    </div>
  );
}

/* ── 调用别名浮窗（PR2）：留空 = 移除（幂等）；409 config_conflict → 刷新 ── */
function AliasModal(props: {
  provider: string;
  model: string;
  current: string;
  fingerprint: string;
  onClose: () => void;
  onNote: (kind: "ok" | "error", text: string) => void;
  onConflict: () => Promise<void>;
}) {
  useModalEscape(props.onClose);
  const qc = useQueryClient();
  const [value, setValue] = useState(props.current);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const save = async () => {
    const aliasVal = value.trim();
    setBusy(true);
    try {
      const r = await postProviderAlias(props.provider, props.model, aliasVal, props.fingerprint);
      if (r.kind === "conflict") {
        setErr("配置已被其他修改更新 — 列表将刷新，请重试");
        await props.onConflict();
        return;
      }
      if (r.kind === "error") {
        setErr(`保存失败：${r.message} — 输入已保留，可更正后重试`);
        return; // 浮窗保持打开、输入不动；不宣称保存成功
      }
      // 块2 T5（§1.2 审视）：保存成功即用服务端确认值失效重取——本页写成功
      // 后无须刷新即见新别名。
      await qc.invalidateQueries({ queryKey: ["cloud-providers"] });
      props.onClose();
      props.onNote("ok", aliasVal ? `调用别名 ${aliasVal} 已保存` : `已移除 ${props.model} 的调用别名`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="if-modal-backdrop"
      onClick={(ev) => {
        if (ev.target === ev.currentTarget) props.onClose();
      }}
    >
      <div className="if-modal" role="dialog" aria-modal="true" aria-label="调用别名">
        <div className="if-modal-title">调用别名 — {props.model}</div>
        <div className="if-modal-body">
          <p className="if-field-hint">
            客户端 model 传此别名即精确调用该模型（上游收到原始模型 ID；目标停用/撤销时明确失败，不回退）。
            {props.current ? (
              <>
                {" "}旧别名 <b className="mono">{props.current}</b> 将被替换，引用它的客户端会受影响。
              </>
            ) : null}
          </p>
          <div className="if-form-row">
            <label className="if-field-label" htmlFor="cpAliasInput">别名</label>
            <input
              className="if-field-input mono"
              id="cpAliasInput"
              type="text"
              placeholder="如 m-x1；留空提交 = 移除别名"
              autoComplete="off"
              spellCheck={false}
              value={value}
              onChange={(ev) => setValue(ev.target.value)}
            />
          </div>
          {err ? <p className="if-field-hint">{err}</p> : null}
        </div>
        <div className="if-modal-actions">
          <button type="button" className="btn btn-sec" onClick={props.onClose}>
            取消
          </button>
          <button type="button" className="btn btn-pri" disabled={busy} onClick={() => void save()}>
            保存
          </button>
        </div>
      </div>
    </div>
  );
}

/* ── 编辑连接浮窗（PR1）：只发变更字段；连接变更 → 真实探针确认（确认前
 * pendingChanges 暂存于状态，不落模块变量） ── */
function EditModal(props: {
  p: CloudProvider | null;
  onClose: () => void;
  onNote: (kind: "ok" | "error" | "info", text: string) => void;
  onConflict: () => Promise<void>;
  setBusyKey: (key: string, on: boolean) => void;
  busy: Record<string, boolean>;
}) {
  const p = props.p;
  useModalEscape(props.onClose);
  const [err, setErr] = useState("");
  const [display, setDisplay] = useState(p?.display_name ?? "");
  const [keyVal, setKeyVal] = useState("");
  const [keyNone, setKeyNone] = useState(false);
  const [openai, setOpenai] = useState(p?.openai_base ?? "");
  const [anthropic, setAnthropic] = useState(p?.anthropic_base ?? "");
  const [enabled, setEnabled] = useState(!!p?.enabled);
  const [disc, setDisc] = useState(!!p?.discovery_enabled);
  const [interval, setInterval_] = useState(String(p?.discovery_interval ?? 3600));
  const [pattern, setPattern] = useState(String(p?.include_pattern ?? ""));
  const [timeout, setTimeout_] = useState(String(p?.timeout ?? 600));
  const [pendingChanges, setPendingChanges] = useState<Record<string, unknown> | null>(null);

  if (!p) return null;
  const externalKey = p.key_source === "external";
  const keyOn = !!p.key_env_set;

  const diff = (): Record<string, unknown> => {
    const changes: Record<string, unknown> = {};
    if (display !== (p.display_name || "")) changes.display_name = display;
    if (keyNone) {
      changes.key_action = "none";
    } else if (!externalKey && keyVal.trim() !== "") {
      changes.key_action = "replace";
      changes.api_key = keyVal.trim();
    }
    if (openai.trim() !== (p.openai_base || "")) changes.openai_base = openai.trim();
    if (anthropic.trim() !== (p.anthropic_base || "")) changes.anthropic_base = anthropic.trim();
    if (!!enabled !== !!p.enabled) changes.enabled = enabled;
    if (!!disc !== !!p.discovery_enabled) changes.discovery_enabled = disc;
    if (interval.trim() !== String(p.discovery_interval || 3600)) {
      const n = Number(interval.trim());
      if (!Number.isInteger(n) || n <= 0) throw new Error("发现间隔：请输入正整数");
      changes.discovery_interval = n;
    }
    if (pattern !== (p.include_pattern || "")) changes.include_pattern = pattern;
    if (timeout.trim() !== String(p.timeout || 600)) {
      const t = Number(timeout.trim());
      if (!Number.isInteger(t) || t <= 0) throw new Error("上游超时：请输入正整数");
      changes.timeout = t;
    }
    return changes;
  };

  const doSend = async (changes: Record<string, unknown>) => {
    props.setBusyKey("provider-update", true);
    try {
      const r = await postProviderUpdate(p.name, p.config_fingerprint || "", changes);
      if (r.kind === "conflict") {
        setErr("配置已被外部修改（手改 YAML 或另一处编辑）— 请关闭后刷新列表重试");
        await props.onConflict(); // 背景刷新，供下次编辑取新指纹
        return;
      }
      if (r.kind === "probe") {
        setErr(`${r.message} — 输入已保留，可更正后重试`);
        return; // 浮窗保持打开、输入不动；不宣称保存成功
      }
      if (r.kind === "error") {
        setErr(`保存失败：${r.message} — 输入已保留，可更正后重试`);
        return;
      }
      props.onClose();
      props.onNote("ok", `Provider ${p.name} 已更新`);
    } finally {
      props.setBusyKey("provider-update", false);
    }
  };

  const save = async () => {
    let changes: Record<string, unknown>;
    try {
      changes = diff();
    } catch (e) {
      setErr((e as Error).message || String(e));
      return;
    }
    if (!Object.keys(changes).length) {
      props.onClose();
      props.onNote("info", "无变更 — 未发送请求");
      return;
    }
    const touchesConn = !!(
      changes.api_key ||
      changes.key_action === "none" ||
      changes.openai_base !== undefined ||
      changes.anthropic_base !== undefined
    );
    if (touchesConn) {
      setPendingChanges(changes); // 确认弹窗确认后才发送
      return;
    }
    await doSend(changes);
  };

  return (
    <div
      className="if-modal-backdrop"
      onClick={(ev) => {
        if (ev.target === ev.currentTarget && !pendingChanges) props.onClose();
      }}
    >
      <div className="if-modal" role="dialog" aria-modal="true" aria-label="编辑连接">
        <div className="if-modal-title">编辑连接 — {p.name}</div>
        <div className="if-modal-body">
          <p className="if-field-hint">
            提供方 ID「{p.name}」不变；显示名仅用于展示，不影响路由。已启用模型、池引用与客户端配置不受编辑影响。
          </p>
          {err ? <p className="if-field-hint">{err}</p> : null}
          <div className="if-form-row">
            <label className="if-field-label" htmlFor="cpEdit-display">显示名</label>
            <input
              className="if-field-input"
              id="cpEdit-display"
              type="text"
              autoComplete="off"
              value={display}
              onChange={(ev) => setDisplay(ev.target.value)}
            />
          </div>
          <div className="if-form-row">
            <label className="if-field-label" htmlFor="cpEdit-key">上游 API Key</label>
            <input
              className="if-field-input mono"
              id="cpEdit-key"
              type="password"
              autoComplete="new-password"
              placeholder="留空不改"
              disabled={externalKey}
              value={keyVal}
              onChange={(ev) => setKeyVal(ev.target.value)}
            />
            {externalKey ? (
              <p className="if-field-hint">外部托管（{p.key_env_var}）— 不可在此覆盖，请在环境中更换</p>
            ) : keyOn ? (
              <p className="if-field-hint">已设置（{p.key_env_var}）— 留空不改</p>
            ) : null}
            <label className="cpm-cap">
              <input
                type="checkbox"
                disabled={externalKey || !keyOn}
                checked={keyNone}
                onChange={(ev) => setKeyNone(ev.target.checked)}
              />
              <span> 移除凭证（改为无 Key 访问）</span>
            </label>
          </div>
          <div className="if-form-row">
            <label className="if-field-label" htmlFor="cpEdit-openai">OpenAI 兼容地址</label>
            <input
              className="if-field-input mono"
              id="cpEdit-openai"
              type="text"
              autoComplete="off"
              spellCheck={false}
              value={openai}
              onChange={(ev) => setOpenai(ev.target.value)}
            />
          </div>
          <div className="if-form-row">
            <label className="if-field-label" htmlFor="cpEdit-anthropic">Anthropic 地址</label>
            <input
              className="if-field-input mono"
              id="cpEdit-anthropic"
              type="text"
              autoComplete="off"
              spellCheck={false}
              value={anthropic}
              onChange={(ev) => setAnthropic(ev.target.value)}
            />
          </div>
          <label className="cpm-cap">
            <input type="checkbox" checked={enabled} onChange={(ev) => setEnabled(ev.target.checked)} />
            <span> 启用该提供方</span>
          </label>
          <details>
            <summary>高级（发现与超时）</summary>
            <label className="cpm-cap">
              <input type="checkbox" checked={disc} onChange={(ev) => setDisc(ev.target.checked)} />
              <span> 自动发现</span>
            </label>
            <div className="if-form-row">
              <label className="if-field-label" htmlFor="cpEdit-interval">发现间隔（秒）</label>
              <input
                className="if-field-input mono"
                id="cpEdit-interval"
                type="text"
                inputMode="numeric"
                value={interval}
                onChange={(ev) => setInterval_(ev.target.value)}
              />
            </div>
            <div className="if-form-row">
              <label className="if-field-label" htmlFor="cpEdit-pattern">发现过滤（include_pattern）</label>
              <input
                className="if-field-input mono"
                id="cpEdit-pattern"
                type="text"
                autoComplete="off"
                spellCheck={false}
                value={pattern}
                onChange={(ev) => setPattern(ev.target.value)}
              />
            </div>
            <div className="if-form-row">
              <label className="if-field-label" htmlFor="cpEdit-timeout">上游超时（秒）</label>
              <input
                className="if-field-input mono"
                id="cpEdit-timeout"
                type="text"
                inputMode="numeric"
                value={timeout}
                onChange={(ev) => setTimeout_(ev.target.value)}
              />
            </div>
          </details>
        </div>
        <div className="if-modal-actions">
          <button type="button" className="btn btn-sec" onClick={props.onClose}>
            取消
          </button>
          <button type="button" className="btn btn-pri" onClick={() => void save()}>
            保存
          </button>
        </div>
      </div>
      {pendingChanges && (
        <ConfirmModal
          title={PROBE_CONFIRM.title}
          body={PROBE_CONFIRM.body}
          onCancel={() => setPendingChanges(null)}
          onOk={async () => {
            const changes = pendingChanges;
            setPendingChanges(null);
            await doSend(changes);
          }}
        />
      )}
    </div>
  );
}

/* ── 确认弹窗（岛内 React 版 #confirmModal；按钮文案 = legacy 确认执行/确认） ── */
export function ConfirmModal(props: {
  title: string;
  body: string;
  danger?: boolean;
  onCancel: () => void;
  onOk: () => void | Promise<void>;
}) {
  return (
    <div className="if-modal-backdrop">
      <div className="if-modal" role="dialog" aria-modal="true">
        <div className="if-modal-title">{props.title}</div>
        <div className="if-modal-body">{props.body}</div>
        <div className="if-modal-actions">
          <button type="button" className="btn btn-sec" onClick={props.onCancel}>
            取消
          </button>
          <button
            type="button"
            className={`btn ${props.danger ? "btn-danger" : "btn-pri"}`}
            onClick={() => void props.onOk()}
          >
            {props.danger ? "确认执行" : "确认"}
          </button>
        </div>
      </div>
    </div>
  );
}

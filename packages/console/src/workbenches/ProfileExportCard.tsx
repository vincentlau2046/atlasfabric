// S1（FR-24/AC-24/T-24）：profile 导出卡——单读 GET /admin/profiles 快照
//（评审护栏①：展示清单=下载内容同一快照，导出禁二次 fetch）；勾选（原生
// checkbox+label）→ 模型标识清单展示 → Blob 下载（revokeObjectURL 延时
// 回收——评审护栏②）；未勾选禁用；排除项说明固定文案只列字段名不回显值
//（P3-④）；成功 role="status"/失败 role="alert"，超限不派发下载（护栏④）。
import { useCallback, useEffect, useMemo, useState } from "react";
import { Button, Card } from "@atlaswork/ui-kit";
import { apiFetch, apiErrorMessage } from "../api/client";
import type { ProfileSpec } from "../api/af/upstreams";
import { buildProfileExport } from "../lib/profileExport";

const EXCLUDED_FIELDS_NOTE = "排除域（不随包携带）：credential_ref（凭据引用）、ingress（入口开关）、"
  + "enabled（启用旗标）、source（来源）、note（备注）、default_route（默认路由旗标）、"
  + "地址与凭据值（bindings/keys 域本卡不读取）；本导出不可用于整代恢复。";

export function ProfileExportCard() {
  const [view, setView] = useState<{ revision: number; profiles: Record<string, ProfileSpec> } | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [note, setNote] = useState<string | null>(null);
  const [alertMsg, setAlertMsg] = useState<string | null>(null);
  const [excluded, setExcluded] = useState<{ id: string; kind: string; reason: string }[]>([]);   // M2：排除清单渲染

  // P4：单发一次单域 GET（不 fetchUpstreamsLayered——地址域从源头不碰）；
  // 快照存 state：展示清单与导出同源（护栏①——导出不二次 fetch）。
  const load = useCallback(async (): Promise<void> => {
    setLoadError(null);
    try {
      const v = await apiFetch<{ revision: number; profiles: Record<string, ProfileSpec> }>("/admin/profiles");
      setView({ revision: v.data.revision, profiles: v.data.profiles ?? {} });
    } catch (e) {
      setLoadError(apiErrorMessage(e));
      setView(null);          // 护栏①：失败显式错误态禁导出，不冒充空列表
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const ids = useMemo(() => (view ? Object.keys(view.profiles) : []), [view]);
  const selectedModels = useMemo(() => {
    if (!view) return [] as string[];
    return [...selected].sort().flatMap((id) => view.profiles[id]?.models ?? []);
  }, [view, selected]);

  const toggle = (id: string, on: boolean): void => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(id); else next.delete(id);
      return next;
    });
  };

  const exportSelected = (): void => {
    if (!view || selected.size === 0) return;
    const r = buildProfileExport(view.profiles, [...selected],
      { sourceVersion: __APP_VERSION__, exportedAt: new Date().toISOString() });
    setExcluded(r.excluded);   // M2：跳过项不静默丢——排除清单渲染（id+reason）
    if (r.error != null || r.file == null) {
      setAlertMsg(r.error ?? "导出被拒。");   // role="alert"；超限只报计数/字节，不派发下载
      setNote(null);
      return;
    }
    const text = JSON.stringify(r.file, null, 2);
    const blob = new Blob([text], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `atlasfabric-profiles-${new Date().toISOString().slice(0, 10)}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 0);   // 护栏②：禁同步 revoke
    setAlertMsg(null);
    setNote(`已导出 ${r.file.profiles.length} 条（${r.byteLength} 字节）。`);
  };

  return (
    <Card title="Profile 导出（跨机携带——手动文件交换）">
      {loadError != null ? (
        <p role="alert" className="af-product__warn" data-testid="profile-export-loaderror">
          读取 profiles 失败：{loadError}（导出已禁用——不冒充空列表）
        </p>
      ) : (
        <>
          {ids.length === 0 ? (
            <p className="af-product__muted" data-testid="profile-export-empty">源配置暂无 profile 条目。</p>
          ) : (
            <div data-testid="profile-export-list">
              {ids.map((id) => (
                <label key={id} className="af-conn__row" style={{ gap: 8 }}>
                  <input type="checkbox" data-testid={`profile-export-check-${id}`}
                    checked={selected.has(id)}
                    onChange={(e) => toggle(id, e.target.checked)} />
                  {id}（{view!.profiles[id].kind}）
                </label>
              ))}
            </div>
          )}
          <p className="af-sb__hint" data-testid="profile-export-models">
            {selectedModels.length > 0
              ? `将携带的模型标识（业务信息，导出前请核对）：${selectedModels.join("、")}`
              : "勾选条目后此处展示将携带的模型标识。"}
          </p>
          <p className="af-sb__hint af-product__muted" data-testid="profile-export-excluded">{EXCLUDED_FIELDS_NOTE}</p>
          <div className="af-conn__row">
            <Button data-testid="profile-export-go" disabled={view == null || selected.size === 0}
              onClick={exportSelected}>导出选中</Button>
            {note != null && <span role="status" className="af-sb__hint" data-testid="profile-export-note">{note}</span>}
            {alertMsg != null && <span role="alert" className="af-product__warn" data-testid="profile-export-alert">{alertMsg}</span>}
          </div>
          {excluded.length > 0 && (
            <div data-testid="profile-export-excluded-list">
              <p className="af-sb__hint af-product__warn">以下条目被跳过（不静默丢）：</p>
              <ul>
                {excluded.map((x) => (
                  <li key={x.id} className="af-sb__hint" data-testid={`profile-export-excluded-${x.id}`}>
                    {x.id}（{x.kind}）：{x.reason}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </Card>
  );
}

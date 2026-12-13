// 0.1.30 MP05（D5/D8）：池编辑宽面板——创建=编辑同面/取消零写入/保存单提交/
// 排序复用 MP03 口/选择器复用 MP04。
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { PoolEditorPanel, type PoolEditorDraft } from "./PoolEditorPanel";
import type { PoolsCatalog, PoolDef } from "../../api/pools";

const CATALOG: PoolsCatalog = {
  local: [{ id: "e1", models: ["lm-1"] }],
  cloud: [{ name: "prov", enabled: true, models: ["cm-1", "cm-2"], model_spec_ids: [] }],
};

function baseDef(over: Partial<PoolDef> = {}): PoolDef {
  return {
    enabled: true, strategy: "priority_failover",
    allowed_locations: ["cloud"], allow_cross_location: false,
    max_attempts: 3, deadline_ms: 60000,
    candidates: [
      { id: "c1", priority: 1, kind: "cloud", provider: "prov", model_id: "cm-1" },
    ],
    ...over,
  };
}

function renderPanel(draft: PoolEditorDraft, onSave = vi.fn()) {
  const onCancel = vi.fn();
  render(<PoolEditorPanel draft={draft} catalog={CATALOG} onSave={onSave} onCancel={onCancel} />);
  return { onSave, onCancel };
}

describe("MP05 池编辑宽面板", () => {
  it("编辑态：字段回填+候选排序（共享口）+移除", async () => {
    const user = userEvent.setup();
    const { onSave } = renderPanel({ name: "fabric-a", isNew: false, def: baseDef() });
    expect((screen.getByTestId("poledit-enabled") as HTMLInputElement).checked).toBe(true);
    await user.click(screen.getByTestId("poledit-cand-down-c1")); // 单元素 no-op → 不重编不报错
    await user.click(screen.getByTestId("poledit-cand-remove-c1"));
    expect(screen.getByTestId("poledit-empty")).toBeInTheDocument();
    await user.click(screen.getByTestId("poledit-save"));
    expect(onSave).toHaveBeenCalledWith("fabric-a",
      expect.objectContaining({ candidates: [] }));
  });

  it("创建态：命名校验（fabric- 前缀）+ 默认字段", async () => {
    const user = userEvent.setup();
    const { onSave } = renderPanel({ name: "fabric-new", isNew: true, def: baseDef({ candidates: [] }) });
    await user.clear(screen.getByTestId("poledit-name"));
    await user.type(screen.getByTestId("poledit-name"), "Bad Name!");
    expect(screen.getByTestId("poledit-name-invalid")).toBeInTheDocument();
    expect((screen.getByTestId("poledit-save") as HTMLButtonElement).disabled).toBe(true);
    await user.clear(screen.getByTestId("poledit-name"));
    await user.type(screen.getByTestId("poledit-name"), "fabric-new2");
    await user.click(screen.getByTestId("poledit-save"));
    expect(onSave).toHaveBeenCalledWith("fabric-new2", expect.objectContaining({ enabled: true }));
  });

  it("D8：取消零写入（onCancel 而非 onSave）+ 字段草稿改动保留在面板内", async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    const onCancel = vi.fn();
    render(<PoolEditorPanel draft={{ name: "fabric-a", isNew: false, def: baseDef() }}
      catalog={CATALOG} onSave={onSave} onCancel={onCancel} />);
    await user.click(screen.getByTestId("poledit-enabled")); // 草稿翻转
    expect((screen.getByTestId("poledit-enabled") as HTMLInputElement).checked).toBe(false);
    await user.click(screen.getByTestId("poledit-cancel"));
    expect(onSave).not.toHaveBeenCalled();
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("MP04 选择器在面板内：多选追加到队尾并重编", async () => {
    const user = userEvent.setup();
    const { onSave } = renderPanel({ name: "fabric-a", isNew: false, def: baseDef() });
    await user.click(screen.getByTestId("poledit-pick"));
    await user.click(screen.getByTestId("poledit-pick-item-cloud:prov/cm-2"));
    await user.click(screen.getByTestId("poledit-pick-confirm"));
    await user.click(screen.getByTestId("poledit-save"));
    expect(onSave).toHaveBeenCalledWith("fabric-a", expect.objectContaining({
      candidates: [
        expect.objectContaining({ id: "c1", priority: 1 }),
        expect.objectContaining({ model_id: "cm-2", priority: 2 }),
      ],
    }));
  });

  it("预算钳制：尝试次数 1–10/超时上限", async () => {
    const user = userEvent.setup();
    const { onSave } = renderPanel({ name: "fabric-a", isNew: false, def: baseDef() });
    const att = screen.getByTestId("poledit-attempts") as HTMLInputElement;
    await user.clear(att);
    await user.type(att, "99");
    const dl = screen.getByTestId("poledit-deadline") as HTMLInputElement;
    await user.clear(dl);
    await user.type(dl, "999999");
    await user.click(screen.getByTestId("poledit-save"));
    expect(onSave).toHaveBeenCalledWith("fabric-a", expect.objectContaining({
      max_attempts: 10, deadline_ms: 300000,
    }));
  });
});

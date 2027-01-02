// 0.1.30 MP04（D4）：候选选择器——分源/搜索/多选/已在池标识/插入位/取消零写入。
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CandidatePicker } from "./CandidatePicker";
import type { PoolsCatalog } from "../../api/pools";

const CATALOG: PoolsCatalog = {
  local: [{ id: "e1", models: ["lm-1", "lm-2"] }],
  cloud: [{ name: "prov", enabled: true, models: ["cm-1", "cm-2", "cm-3"], model_spec_ids: [] }],
  profiles: [{ id: "u1", enabled: true, models: ["pm-1"] }],
};

function renderPicker(over: Partial<Parameters<typeof CandidatePicker>[0]> = {}) {
  const onConfirm = vi.fn();
  const onCancel = vi.fn();
  render(<CandidatePicker
    catalog={over.catalog ?? CATALOG}
    existingKeys={over.existingKeys ?? new Set(["cloud:prov/cm-2"])}
    onConfirm={over.onConfirm ?? onConfirm}
    onCancel={over.onCancel ?? onCancel}
  />);
  return { onConfirm, onCancel };
}

describe("MP04 候选选择器", () => {
  it("分来源标签切换目录（云端默认）+ 搜索过滤", async () => {
    const user = userEvent.setup();
    renderPicker();
    const list = screen.getByTestId("candpick-list");
    expect(list.textContent).toContain("cloud:prov/cm-1");
    await user.click(screen.getByTestId("candpick-src-local"));
    expect(list.textContent).toContain("local:e1/lm-1");
    await user.type(screen.getByTestId("candpick-search"), "lm-2");
    expect(list.textContent).toContain("local:e1/lm-2");
    expect(list.textContent).not.toContain("lm-1");
  });

  it("已在池中：标注+禁选（D4 不可重复加入）", () => {
    renderPicker();
    const box = screen.getByTestId("candpick-item-cloud:prov/cm-2") as HTMLInputElement;
    expect(box.disabled).toBe(true);
    expect(screen.getByTestId("candpick-inpool-cloud:prov/cm-2")).toBeInTheDocument();
  });

  it("多选+插入位默认追加：确认回传 keys+insert", async () => {
    const user = userEvent.setup();
    const { onConfirm } = renderPicker();
    await user.click(screen.getByTestId("candpick-item-cloud:prov/cm-1"));
    await user.click(screen.getByTestId("candpick-item-cloud:prov/cm-3"));
    expect(screen.getByTestId("candpick-preview").textContent).toContain("新增 2 项");
    await user.click(screen.getByTestId("candpick-confirm"));
    expect(onConfirm).toHaveBeenCalledWith(["cloud:prov/cm-1", "cloud:prov/cm-3"],
      { mode: "append", position: 1 });
  });

  it("指定位置插入：mode=position 传位次（1 起）", async () => {
    const user = userEvent.setup();
    const { onConfirm } = renderPicker();
    await user.click(screen.getByTestId("candpick-item-cloud:prov/cm-1"));
    await user.selectOptions(screen.getByTestId("candpick-insert-mode"), "position");
    await user.clear(screen.getByTestId("candpick-insert-pos"));
    await user.type(screen.getByTestId("candpick-insert-pos"), "2");
    await user.click(screen.getByTestId("candpick-confirm"));
    expect(onConfirm).toHaveBeenCalledWith(["cloud:prov/cm-1"], { mode: "position", position: 2 });
  });

  it("取消零写入：onCancel 回调（父面草稿保留由父面状态保证）", async () => {
    const user = userEvent.setup();
    const { onCancel } = renderPicker();
    await user.click(screen.getByTestId("candpick-item-cloud:prov/cm-1"));
    await user.click(screen.getByTestId("candpick-cancel"));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});

it("加入前展示插入后的完整顺序，更改插入位置立即更新", async () => {
  const user = userEvent.setup();
  renderPicker();
  await user.click(screen.getByTestId("candpick-item-cloud:prov/cm-1"));
  const preview = screen.getByTestId("candpick-preview");
  expect(preview).toHaveTextContent(/cm-2.*cm-1/);
  await user.selectOptions(screen.getByTestId("candpick-insert-mode"), "first");
  expect(preview).toHaveTextContent(/cm-1.*cm-2/);
});

describe("0.1.86 本地引擎目录双键兼容与纳入指引", () => {
  it("仅返回 engines 键（网关真实形态）时「本地」列表正常显示并可选入", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    renderPicker({
      catalog: {
        engines: [{ id: "atlasinfer-qwen4", models: ["qwen4-35b-a3b-nvfp4"], pool_managed: true, task: "llm" }],
        cloud: [],
      },
      existingKeys: new Set(),
      onConfirm,
    });
    await user.click(screen.getByTestId("candpick-src-local"));
    expect(screen.getByTestId("candpick-list").textContent).toContain("local:atlasinfer-qwen4/qwen4-35b-a3b-nvfp4");
    await user.click(screen.getByTestId("candpick-item-local:atlasinfer-qwen4/qwen4-35b-a3b-nvfp4"));
    await user.click(screen.getByTestId("candpick-confirm"));
    expect(onConfirm).toHaveBeenCalledWith(
      ["local:atlasinfer-qwen4/qwen4-35b-a3b-nvfp4"],
      { mode: "append", position: 1 },
    );
  });

  it("无已纳入模型池的本地引擎时显示可操作引导文案", async () => {
    const user = userEvent.setup();
    renderPicker({
      catalog: { engines: [], cloud: [] },
      existingKeys: new Set(),
    });
    await user.click(screen.getByTestId("candpick-src-local"));
    expect(screen.getByTestId("candpick-empty-hint").textContent).toContain("纳入模型池管理");
  });
});

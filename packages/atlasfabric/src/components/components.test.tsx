import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Badge } from "./Badge";
import { Button } from "./Button";
import { Card } from "./Card";
import { Drawer } from "./Drawer";

describe("F2 基础组件", () => {
  it("Button 渲染 variant 类与类型缺省（type=button 防表单误提交）", () => {
    render(<Button variant="primary">保存</Button>);
    const btn = screen.getByRole("button", { name: "保存" });
    expect(btn).toHaveClass("af-btn", "af-btn--primary");
    expect(btn).toHaveAttribute("type", "button");
  });

  it("Button 透传 disabled 与原生属性", () => {
    render(<Button disabled aria-label="重启网关">重启</Button>);
    expect(screen.getByRole("button", { name: "重启网关" })).toBeDisabled();
  });

  it("Badge 渲染 tone 类并携带 role=status", () => {
    render(<Badge tone="ok">运行中</Badge>);
    const badge = screen.getByText("运行中");
    expect(badge).toHaveClass("af-badge", "af-badge--ok");
    expect(badge).toHaveAttribute("role", "status");
  });

  it("Card 渲染 title/actions/body 结构（无 title 不渲染空头）", () => {
    const { rerender } = render(
      <Card title="网关控制" actions={<button>编辑</button>}>
        <p>内容</p>
      </Card>,
    );
    expect(screen.getByText("网关控制").className).toContain("af-card__title");
    expect(screen.getByText("编辑").closest(".af-card__actions")).not.toBeNull();

    rerender(<Card><p>裸内容</p></Card>);
    expect(document.querySelector(".af-card__head")).toBeNull();
    expect(document.querySelector(".af-card__body")).not.toBeNull();
  });
});

/* S5 标准控件（O5 设计 §2）：抽屉 Esc 关闭 + 结构契约。 */
describe("Drawer 键盘契约四项（Q10 T3 / F11）", () => {
  it("①初始焦点落首个可聚焦元素（关闭钮）", () => {
    render(<Drawer open onClose={() => {}} title="编排">
      <button type="button">抽屉内动作</button>
    </Drawer>);
    expect(document.activeElement).toBe(screen.getByTestId("af-drawer-close"));
  });

  it("②Tab/Shift+Tab 面板内循环（焦点不逃逸）", async () => {
    const user = userEvent.setup();
    render(<Drawer open onClose={() => {}} title="编排">
      <button type="button" data-testid="d-btn-a">A</button>
      <button type="button" data-testid="d-btn-b">B</button>
    </Drawer>);
    // 初始焦点=关闭钮（面板内首项）→ Tab → A → Tab → B → Tab 回绕关闭钮
    expect(document.activeElement).toBe(screen.getByTestId("af-drawer-close"));
    await user.keyboard("{Tab}");
    expect(document.activeElement).toBe(screen.getByTestId("d-btn-a"));
    await user.keyboard("{Tab}");
    expect(document.activeElement).toBe(screen.getByTestId("d-btn-b"));
    await user.keyboard("{Tab}");
    expect(document.activeElement).toBe(screen.getByTestId("af-drawer-close"));
    // Shift+Tab 反向回绕：关闭钮 → B
    await user.keyboard("{Shift>}{Tab}{/Shift}");
    expect(document.activeElement).toBe(screen.getByTestId("d-btn-b"));
  });

  it("④关闭后焦点恢复打开前触发元素", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <>
        <button type="button" data-testid="trigger">打开</button>
        <Drawer open={false} onClose={() => {}} title="编排"><p>x</p></Drawer>
      </>,
    );
    screen.getByTestId("trigger").focus();
    rerender(
      <>
        <button type="button" data-testid="trigger">打开</button>
        <Drawer open onClose={() => {}} title="编排"><p>x</p></Drawer>
      </>,
    );
    expect(screen.getByTestId("af-drawer")).toBeInTheDocument();
    rerender(
      <>
        <button type="button" data-testid="trigger">打开</button>
        <Drawer open={false} onClose={() => {}} title="编排"><p>x</p></Drawer>
      </>,
    );
    expect(document.activeElement).toBe(screen.getByTestId("trigger"));
  });
});

describe("Drawer（S5 标准控件）", () => {
  it("open=false 不渲染；open=true 渲染 dialog + 遮罩 + 关闭钮", () => {
    const { rerender } = render(
      <Drawer open={false} onClose={() => {}} title="编排">
        <p>内容</p>
      </Drawer>,
    );
    expect(screen.queryByTestId("af-drawer")).toBeNull();
    rerender(
      <Drawer open onClose={() => {}} title="编排">
        <p>内容</p>
      </Drawer>,
    );
    expect(screen.getByTestId("af-drawer")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "编排" })).toHaveAttribute("aria-modal", "true");
    expect(screen.getByTestId("af-drawer-close")).toBeInTheDocument();
  });

  it("Esc 关闭（窗口级 keydown，open 时才挂监听）", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<Drawer open onClose={onClose} title="编排"><p>内容</p></Drawer>);
    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);
    // Q10 T3 后初始焦点=关闭钮——Enter 激活属合法键盘路径；非激活键不关：
    await user.keyboard("{a}");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("关闭钮与遮罩点击关闭", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const { container } = render(
      <Drawer open onClose={onClose} title="编排"><p>内容</p></Drawer>,
    );
    await user.click(screen.getByTestId("af-drawer-close"));
    expect(onClose).toHaveBeenCalledTimes(1);
    await user.click(container.querySelector(".af-drawer__overlay") as Element);
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});

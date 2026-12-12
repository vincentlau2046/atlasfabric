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
    await user.keyboard("{Enter}");
    expect(onClose).toHaveBeenCalledTimes(1);  // 非 Esc 不关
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

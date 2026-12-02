import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Badge } from "./Badge";
import { Button } from "./Button";
import { Card } from "./Card";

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

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { UsagePage } from "./UsagePage";

describe("UsagePage", () => {
  it("整页建设中（阶段③-3 观测块）：卡标题唯一，正文不重复标题", () => {
    render(<UsagePage />);
    expect(screen.getByRole("heading", { name: "用量" })).toBeInTheDocument();
    expect(screen.getByTestId("uc-title")).toHaveTextContent("建设中");
    expect(screen.getByTestId("uc-title")).not.toHaveTextContent("用量");
    expect(screen.getByText(/阶段③-3/)).toBeInTheDocument();
  });
});

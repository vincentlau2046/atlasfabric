import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { UsagePage } from "./UsagePage";

describe("UsagePage", () => {
  it("整页建设中（阶段③-3 观测块）", () => {
    render(<UsagePage />);
    expect(screen.getByTestId("uc-title")).toHaveTextContent("用量");
    expect(screen.getByText(/阶段③-3/)).toBeInTheDocument();
  });
});

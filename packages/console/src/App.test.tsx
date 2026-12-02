import { render, screen } from "@testing-library/react";
import App from "./App";

// P0 骨架契约：控制台可渲染 + dist 版本 footer 常显（§5.2「版本可见」——
// 人眼可辨静默陈旧，CI 失败 dist 不更新时 footer 停在旧版本）。
describe("App", () => {
  it("renders console shell with dist version footer", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "InferFabric Console" })).toBeInTheDocument();
    expect(screen.getByTestId("dist-version")).toHaveTextContent("0.1.0");
  });
});

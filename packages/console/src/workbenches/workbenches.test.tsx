/* S6 骨架：六工作台占位挂载契约（每台 data-testid；S7 逐台填实并扩写测试）。 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StatusWorkbench } from "./StatusWorkbench";
import { PoolsWorkbench } from "./PoolsWorkbench";
import { LocalWorkbench } from "./LocalWorkbench";
import { CloudWorkbench } from "./CloudWorkbench";
import { UsageWorkbench } from "./UsageWorkbench";
import { SettingsWorkbench } from "./SettingsWorkbench";

describe("六工作台骨架挂载", () => {
  const CASES: [string, React.ReactElement][] = [
    ["status", <StatusWorkbench />],
    ["pools", <PoolsWorkbench />],
    ["local", <LocalWorkbench />],
    ["cloud", <CloudWorkbench />],
    ["usage", <UsageWorkbench />],
    ["settings", <SettingsWorkbench />],
  ];

  for (const [zone, ui] of CASES) {
    it(`${zone} 工作台挂载（data-testid=workbench-${zone}）`, () => {
      render(ui);
      expect(screen.getByTestId(`workbench-${zone}`)).toBeInTheDocument();
    });
  }
});

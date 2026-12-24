// W1 · T-21：asyncView 六态判定单测（FR-21 公共数据视图；评审 W1-3 黏合钉）。
import { describe, expect, it } from "vitest";
import { asyncView } from "./AsyncSection";

const BASE = { isPending: false, isError: false, isFetching: false,
               dataUpdatedAt: 1000, data: { rows: [1] } };

describe("asyncView 六态", () => {
  it("首次载入（无数据且在取）", () => {
    expect(asyncView({ ...BASE, isPending: true, data: undefined }).phase)
      .toBe("loading");
  });

  it("空结果（数据在，谓词判空）", () => {
    expect(asyncView({ ...BASE, isEmpty: () => true }).phase).toBe("empty");
  });

  it("刷新中（有数据且在取——旧数据在场不闪空）", () => {
    expect(asyncView({ ...BASE, isFetching: true }).phase).toBe("refreshing");
  });

  it("stale：刷新失败但有最近成功数据（保留 lastSuccessAt）", () => {
    const v = asyncView({ ...BASE, isError: true });
    expect(v.phase).toBe("stale");
    expect(v.lastSuccessAt).toBe(1000);
  });

  it("error：首取失败（无最近成功）", () => {
    expect(asyncView({ ...BASE, isError: true, dataUpdatedAt: 0,
                       data: undefined }).phase).toBe("error");
  });

  it("no-permission：restricted 消费 restricted_sections 判定（W1-3 ②）", () => {
    expect(asyncView({ ...BASE, restricted: true }).phase)
      .toBe("no-permission");
  });

  it("配置代次漂移 → stale（唯一 staleness 源=块2 令牌经入参，W1-3 ①）", () => {
    expect(asyncView({ ...BASE, configVersionDrift: true }).phase).toBe("stale");
  });

  it("ok：正常有数", () => {
    expect(asyncView(BASE).phase).toBe("ok");
  });
});

import { Shell } from "./shell/Shell";
import { useConfigSync } from "./features/sync/configSync";

export default function App() {
  // 块2 T1：App 级单一版本轮询（B2-1）——全仓唯一 config/version 定时器；
  // 各页投影由本层代变更失效驱动，不再自建数据轮询（T2 逐页接入）。
  useConfigSync();
  return <Shell />;
}

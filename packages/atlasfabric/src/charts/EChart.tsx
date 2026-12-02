import { useEffect, useRef } from "react";
import * as echarts from "echarts";

export type EChartTheme = "dark" | "light";

export interface EChartProps {
  /** 声明式 option（K3：页面只见 props，实例归封装层） */
  option: echarts.EChartsCoreOption;
  /** 缺省跟随宿主（不传 = echarts 默认）；P1b 起由主题 Context 注入 */
  theme?: EChartTheme;
  height?: number | string;
  className?: string;
  ariaLabel?: string;
}

/**
 * F5 图表封装：echarts React 壳。
 * K3 边界：init/dispose/resize/setOption 全在此层——页面卸载即 dispose（防实例泄漏，
 * 旧 dashboard 轮询重建 DOM 的 echarts 泄漏是已知痛点类）；option 变更走
 * notMerge 单入口（避免 merge 残留旧系列）。
 */
export function EChart({ option, theme, height = 240, className = "", ariaLabel }: EChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<ReturnType<typeof echarts.init> | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;
    const chart = echarts.init(containerRef.current, theme, { renderer: "svg" });
    chartRef.current = chart;
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
      chartRef.current = null;
    };
  }, [theme]);

  useEffect(() => {
    chartRef.current?.setOption(option, { notMerge: true });
  }, [option]);

  return (
    <div
      ref={containerRef}
      className={className}
      style={{ width: "100%", height }}
      role="img"
      aria-label={ariaLabel}
    />
  );
}

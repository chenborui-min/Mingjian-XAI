import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import {
  BarChart,
  LineChart,
  HeatmapChart,
  ScatterChart,
  GraphChart,
} from "echarts/charts";
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  VisualMapComponent,
  TitleComponent,
  MarkLineComponent,
  ToolboxComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";

echarts.use([
  BarChart,
  LineChart,
  HeatmapChart,
  ScatterChart,
  GraphChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  VisualMapComponent,
  TitleComponent,
  MarkLineComponent,
  ToolboxComponent,
  CanvasRenderer,
]);

export function Chart({
  option,
  height = 300,
  label,
  hint,
}: {
  option: EChartsCoreOption;
  height?: number;
  label: string;
  hint?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const instance = echarts.init(ref.current, undefined, {
      renderer: "canvas",
    });
    const baseToolbox = {
      right: 4,
      top: 0,
      itemSize: 12,
      feature: {
        saveAsImage: {
          show: true,
          title: "保存为PNG图片",
          name: label.replace(/[\\/:*?"<>|]/g, "-"),
          pixelRatio: 2,
          backgroundColor: "#ffffff",
        },
      },
    };
    const given = (option.toolbox || {}) as {
      feature?: Record<string, unknown>;
      [k: string]: unknown;
    };
    instance.setOption({
      textStyle: {
        fontFamily: "Inter, Microsoft YaHei, sans-serif",
        color: "#607080",
      },
      animationDuration: 350,
      ...option,
      toolbox: {
        ...baseToolbox,
        ...given,
        feature: { ...baseToolbox.feature, ...(given.feature || {}) },
      },
      tooltip: { confine: true, ...((option.tooltip || {}) as object) },
      animation: !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    });
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(ref.current);
    return () => {
      observer.disconnect();
      instance.dispose();
    };
  }, [option, label]);
  return (
    <>
      <div
        ref={ref}
        style={{ height, width: "100%" }}
        role="img"
        aria-label={label}
      />
      {hint ? (
        <details className="chart-hint">
          <summary>怎么看这张图</summary>
          <p>{hint}</p>
        </details>
      ) : null}
    </>
  );
}

export const palette = [
  "#267c75",
  "#5c72bc",
  "#c99050",
  "#8a78a8",
  "#58949d",
  "#b36c78",
];

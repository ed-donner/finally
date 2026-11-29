import { ColorType, CrosshairMode, LineStyle, type DeepPartial, type ChartOptions } from "lightweight-charts";

export const chartOptions: DeepPartial<ChartOptions> = {
  autoSize: true,
  layout: {
    background: { type: ColorType.Solid, color: "transparent" },
    textColor: "#7d8590",
    fontFamily: '"JetBrains Mono", ui-monospace, monospace',
    fontSize: 10,
    attributionLogo: false,
  },
  grid: {
    vertLines: { color: "rgba(42, 50, 61, 0.45)", style: LineStyle.Dotted },
    horzLines: { color: "rgba(42, 50, 61, 0.45)", style: LineStyle.Dotted },
  },
  rightPriceScale: { borderColor: "#1f2630" },
  timeScale: { borderColor: "#1f2630", timeVisible: true, secondsVisible: true },
  crosshair: {
    mode: CrosshairMode.Normal,
    vertLine: { color: "#3a4350", labelBackgroundColor: "#1f2630" },
    horzLine: { color: "#3a4350", labelBackgroundColor: "#1f2630" },
  },
};

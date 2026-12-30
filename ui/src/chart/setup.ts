// The one chart setup of the app (step 7b; 7c's fitness and records charts use it too). Every chart is made here,
// so nothing about ECharts is decided per page:
// - **piece by piece**: only what the charts use is imported (`echarts/core`, the lines, the bars, the grid, the
//   tooltip, the axis pointer, the zoom, the mark line, the canvas renderer), so the chunk stays as small as
//   ECharts allows (the mark line, step 7c: the form chart's chosen day and its zero line; the bars: the sleep chart);
// - **the tooltip is drawn in the canvas** (`renderMode: 'richText'`): the default HTML tooltip writes style
//   attributes, which the app policy (`style-src 'self'`) refuses (ui/README.md, "The content policy");
// - **days are UTC** (`useUTC`): a chart's dates are calendar days (format/units.ts, `dayToUtcMs`), never the
//   browser's own zone;
// - no animation (the charts redraw on a zoom and a hover; and a browser check can read a chart at once).
// This module is loaded only by a page part that draws a chart (through lazyPage): the entry chunk never holds
// ECharts (a Python test reads the build). The workout page's charts and the form chart both import it, so Vite
// puts it and ECharts into one chunk of their own that both load (a Python test reads that too).
import { BarChart, LineChart } from 'echarts/charts'
import {
  AxisPointerComponent,
  DataZoomComponent,
  GridComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components'
import { init, use, type ComposeOption, type ECharts } from 'echarts/core'
import type { BarSeriesOption, LineSeriesOption } from 'echarts/charts'
import type {
  AxisPointerComponentOption,
  DataZoomComponentOption,
  GridComponentOption,
  MarkLineComponentOption,
  TooltipComponentOption,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

use([BarChart, LineChart, GridComponent, TooltipComponent, AxisPointerComponent, DataZoomComponent, MarkLineComponent,
  CanvasRenderer])

export type ChartOption = ComposeOption<
  | BarSeriesOption
  | LineSeriesOption
  | GridComponentOption
  | TooltipComponentOption
  | AxisPointerComponentOption
  | DataZoomComponentOption
  | MarkLineComponentOption
>

/** What every chart starts from. */
export const BASE: ChartOption = {
  useUTC: true,
  animation: false,
  textStyle: { fontFamily: 'system-ui, sans-serif', fontSize: 11 },
}

/** The tooltip every chart uses: drawn in the canvas, never as HTML. */
export function tooltip(formatter: TooltipComponentOption['formatter']): TooltipComponentOption {
  return { trigger: 'axis', renderMode: 'richText', confine: true, formatter }
}

/** A chart in `container` (canvas); `follow` keeps it sized to its container. */
export function newChart(container: HTMLElement): { chart: ECharts; stop: () => void } {
  const chart = init(container, undefined, { renderer: 'canvas' })
  const sized = new ResizeObserver(() => chart.resize())
  sized.observe(container)
  return {
    chart,
    stop: () => {
      sized.disconnect()
      chart.dispose()
    },
  }
}

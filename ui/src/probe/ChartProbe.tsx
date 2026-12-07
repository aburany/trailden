// ECharts, imported piece by piece (only what a line chart with a tooltip needs). The tooltip is drawn in the
// canvas (`renderMode: 'richText'`): the default HTML tooltip writes style attributes, which the app policy
// (`style-src 'self'`) refuses. `?tooltip=html` draws the HTML one, for the browser check's comparison only.
// Days are calendar dates in UTC (`useUTC`, units.dayToUtcMs): never a local Date.
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { init, use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { useEffect, useRef, useState } from 'react'
import { addDays, dayToUtcMs } from '../format/units'

use([LineChart, GridComponent, TooltipComponent, CanvasRenderer])

const FIRST = '2026-01-05'
const POINTS: [number, number][] = Array.from({ length: 120 }, (_, i) => [
  dayToUtcMs(addDays(FIRST, i)),
  Math.round((40 + 25 * Math.sin(i / 9) + i / 6) * 10) / 10,
])

export default function ChartProbe() {
  const container = useRef<HTMLDivElement>(null)
  const [state, setState] = useState('loading')
  useEffect(() => {
    if (container.current === null) return
    const html = new URLSearchParams(window.location.search).get('tooltip') === 'html'
    const chart = init(container.current, undefined, { renderer: 'canvas' })
    chart.on('finished', () => setState('ready'))
    chart.setOption({
      useUTC: true,
      animation: false,
      grid: { left: 40, right: 24, top: 40, bottom: 32 },
      tooltip: { trigger: 'axis', renderMode: html ? 'html' : 'richText' },
      xAxis: { type: 'time', splitNumber: 4 },
      yAxis: { type: 'value', name: 'fitness' },
      series: [{ type: 'line', name: 'fitness', data: POINTS, showSymbol: false }],
    })
    const resize = () => chart.resize()
    window.addEventListener('resize', resize)
    return () => {
      window.removeEventListener('resize', resize)
      chart.dispose()
    }
  }, [])
  return <div ref={container} data-probe-chart={state} className="mt-4 h-72 w-full" />
}

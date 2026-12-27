// One sport's level over the years (batch 6, the page "Progress"): a line in per cent against the last day (0 %), up is
// always better or faster, and round it the range the true value lies in 4 times in 5. Where there were too few workouts
// both stop: a gap, never a line that sinks. For swims each mark of the axis also says the pace it stands for. No goal, no
// colour that judges. Loaded only through lazyPage: ECharts' chunk (setup.ts).
//
// When drawn it says so on its container (the browser check reads it): data-chart="ready", data-points (days with a
// level), data-gaps (days without one).
import type { ECharts } from 'echarts/core'
import { useEffect, useRef, useState } from 'react'
import type { ProgressLine } from '../api/progress'
import { dayToUtcMs, formatDay, utcMsToDay } from '../format/units'
import { alone, axis, paceAt, rangeText, signed } from '../pages/progressText'
import { PROGRESS_COLOURS } from './colours'
import { BASE, newChart, tooltip, type ChartOption } from './setup'

const A_YEAR_MS = 365 * 86_400_000
const MONTHS_UP_TO_MS = 2.5 * A_YEAR_MS

function optionOf(line: ProgressLine, paceNow: number | null): ChartOption {
  const x = line.days.map(dayToUtcMs)
  const at = new Map(x.map((ms, i) => [ms, i]))
  const { min, max, interval } = axis(line)
  const dots = alone(line.changes)
  // The range is two lines, one on the other: its lower end (not drawn) and the room up to its upper end (filled). Cut at
  // the plot's edges here: a stacked area knows no axis.
  const within = (value: number) => Math.min(max, Math.max(min, value))
  const low = line.lows.map((value) => (value === null ? null : within(value)))
  const room = line.highs.map((value, i) => (value === null || low[i] === null ? null : within(value) - (low[i] ?? 0)))
  const range = { type: 'line', stack: 'range', stackStrategy: 'all', symbol: 'none', silent: true, lineStyle: { width: 0 } } as const
  return {
    ...BASE,
    grid: { left: 48, right: 14, top: 12, bottom: 26 },
    // Over years, a mark for each year only: with the months between them a phone had no room for the year.
    xAxis: { type: 'time', min: x[0], max: x.at(-1), ...((x.at(-1) ?? 0) - x[0] > MONTHS_UP_TO_MS ? { minInterval: A_YEAR_MS } : {}), 
      axisLabel: { hideOverlap: true, color: PROGRESS_COLOURS.words }, axisLine: { lineStyle: { color: PROGRESS_COLOURS.zero } }, splitLine: { show: false } },
    yAxis: {
      type: 'value', min, max, interval,
      axisLabel: {
        formatter: (value: number) => signed(value) + (paceNow === null ? '' : `\n${paceAt(paceNow, value)}`),
        lineHeight: 13, color: PROGRESS_COLOURS.words,
      },
      splitLine: { lineStyle: { color: PROGRESS_COLOURS.grid } },
    },
    axisPointer: { label: { show: false } },
    tooltip: tooltip((params: unknown) => {
      const first = Array.isArray(params) ? params[0] : params
      const ms = (first as { value?: [number, number] } | undefined)?.value?.[0]
      const i = typeof ms === 'number' ? at.get(ms) : undefined
      if (typeof ms !== 'number' || i === undefined) return ''
      const change = line.changes[i]
      if (change === null) return `${formatDay(utcMsToDay(ms))}\nToo few workouts around this day`
      const pace = paceNow === null ? '' : `\nAbout ${paceAt(paceNow, change)} per 100 m`
      return `${formatDay(utcMsToDay(ms))}\nLevel: ${signed(change)}${pace}\nLikely: ${rangeText({ low: line.lows[i], high: line.highs[i] }) ?? ''}`
    }),
    series: [
      { ...range, id: 'low', data: x.map((ms, i) => [ms, low[i]]) },
      { ...range, id: 'range', data: x.map((ms, i) => [ms, room[i]]), areaStyle: { color: PROGRESS_COLOURS.range, opacity: 1 } },
      { id: 'level', type: 'line', connectNulls: false, showSymbol: false, symbol: 'circle', symbolSize: 7,
        data: x.map((ms, i) => [ms, line.changes[i]]), lineStyle: { color: PROGRESS_COLOURS.level, width: 2 }, itemStyle: { color: PROGRESS_COLOURS.level } },
      { id: 'alone', type: 'line', showSymbol: true, showAllSymbol: true, silent: true, symbol: 'circle', symbolSize: 5,
        data: [...dots].map((i) => [x[i], line.changes[i]]), lineStyle: { width: 0 }, itemStyle: { color: PROGRESS_COLOURS.level } },
    ],
  } as ChartOption
}

export default function ProgressChart({ line, paceNow, label }: { line: ProgressLine; paceNow: number | null; label: string }) {
  const box = useRef<HTMLDivElement>(null)
  const chartRef = useRef<ECharts | null>(null)
  const [ready, setReady] = useState(false)

  useEffect(() => {
    if (box.current === null) return undefined
    const { chart, stop } = newChart(box.current)
    chartRef.current = chart
    chart.on('finished', () => setReady(true))
    return () => {
      stop()
      chartRef.current = null
    }
  }, [])

  useEffect(() => {
    setReady(false)
    chartRef.current?.setOption(optionOf(line, paceNow), { notMerge: true })
  }, [line, paceNow])

  const levels = line.changes.filter((change) => change !== null).length
  return (
    <div
      ref={box}
      role="img"
      aria-label={label}
      data-chart={ready ? 'ready' : 'loading'}
      data-points={levels}
      data-gaps={line.changes.length - levels}
      className="h-64 w-full sm:h-72"
    />
  )
}

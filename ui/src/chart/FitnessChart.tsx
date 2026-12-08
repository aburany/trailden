// The form chart (step 7c): one scope's fitness and fatigue (points) above its form, with a sport's usual level of
// form next to it (percent, dashed); the classic number's form is in points, and its usual level is always 0: a
// dashed zero line. Nothing else is drawn on it: no shaded zone, no band, no word of risk (Ákos, 7c): form is
// shown as it is stored, next to its usual level.
//
// A number before the day it is settled from (the first 126 days of the history) is still building up: drawn
// faint and dashed (fitnessSeries.ts), never hidden. The form axis runs over the settled values (`formAxis`, the
// page's: review of 7c, S3), so a sport's start-up (down to about -600 %) doesn't squash the years after it; the
// start-up beyond it is cut off at the plot's edge, and the page says so. Zoom with the wheel, a pinch or the
// slider (on the days the page loaded: no call). A click or a tap on a day chooses it (`onChoose`): the page
// explains it below, and the chart marks it with a line. The heights follow the screen, a phone turned too.
// Loaded only through lazyPage: ECharts' chunk (chart/setup.ts).
//
// When drawn it says so on its container (the browser check reads it): data-chart="ready", data-scope,
// data-days (the days drawn), data-chosen (the day marked), data-zoom (the zoom window, start and end in percent
// of the days, as ECharts holds it) and data-form-axis (the form axis's lowest and highest value, read back from
// ECharts at the plot's bottom and top edges: what it drew, not what the page asked). Whether the usual level is
// drawn the check reads from the canvas itself (its colour, colours.ts), not from here.
import type { ECharts } from 'echarts/core'
import { useEffect, useRef, useState } from 'react'
import type { FitnessChart as Answer } from '../api/fitness'
import { dayToUtcMs, formatDay, percent, pointsOne, type Day } from '../format/units'
import { COLOURS } from './colours'
import { dayAt, modelSettledFrom, pairs, splitSettled, type FormAxis } from './fitnessSeries'
import { BASE, newChart, tooltip, type ChartOption } from './setup'

const TOP_PX = 32
const GAP_PX = 52
const SLIDER_PX = 56
const WIDE = '(min-width: 640px)' // Tailwind's sm: the taller plots

/** Whether the screen is wide (the taller plots), following it: a phone turned changes the heights. */
function useWide(): boolean {
  const [wide, setWide] = useState(() => window.matchMedia(WIDE).matches)
  useEffect(() => {
    const query = window.matchMedia(WIDE)
    const follow = () => setWide(query.matches)
    follow()
    query.addEventListener('change', follow)
    return () => query.removeEventListener('change', follow)
  }, [])
  return wide
}

function heights(wide: boolean): { upper: number; lower: number; total: number } {
  const upper = wide ? 170 : 130
  const lower = wide ? 140 : 110
  return { upper, lower, total: TOP_PX + upper + GAP_PX + lower + SLIDER_PX }
}

function optionOf(data: Answer, chosen: Day | null, wide: boolean, axis: FormAxis | null): ChartOption {
  const { upper, lower } = heights(wide)
  const percentForm = data.form_unit === 'percent'
  const formText = (value: number | null | undefined) => (percentForm ? percent(value) : pointsOne(value))
  const marks = (grid: 0 | 1) => {
    const lines: object[] = []
    if (chosen !== null) {
      lines.push({ xAxis: dayToUtcMs(chosen), lineStyle: { color: COLOURS.chosen, type: 'solid', width: 1 }, label: { show: false } })
    }
    if (grid === 1 && !percentForm) {
      // The classic number's usual level: always 0.
      lines.push({ yAxis: 0, lineStyle: { color: COLOURS.zero, type: 'dashed', width: 1.5 },
        label: { show: true, position: 'insideEndTop', formatter: 'usual level: 0', color: COLOURS.zero } })
    }
    return {
      id: `marks-${grid}`, type: 'line', xAxisIndex: grid, yAxisIndex: grid, data: [], silent: true,
      tooltip: { show: false },
      markLine: { silent: true, symbol: 'none', animation: false, data: lines },
    }
  }
  const from = modelSettledFrom(data.settled_from)
  const line = (id: string, grid: 0 | 1, key: 'fitness' | 'fatigue' | 'form', colour: string) => {
    const { building, settled } = splitSettled(data.days, data[key], from)
    const common = { xAxisIndex: grid, yAxisIndex: grid, type: 'line', showSymbol: false, connectNulls: false } as const
    return [
      { ...common, id: `${id}-building`, data: building,
        lineStyle: { color: colour, width: 1.25, type: 'dashed', opacity: 0.45 }, itemStyle: { color: colour } },
      { ...common, id, data: settled, lineStyle: { color: colour, width: 1.75 }, itemStyle: { color: colour } },
    ]
  }
  const usual = data.usual === null ? [] : [{
    id: 'usual', type: 'line', xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, connectNulls: false,
    data: pairs(data.days, data.usual), silent: true,
    lineStyle: { color: COLOURS.usual, width: 2, type: 'dashed' }, itemStyle: { color: COLOURS.usual },
  }]
  const at = new Map(data.days.map((day, i) => [dayToUtcMs(day), i]))
  return {
    ...BASE,
    grid: [
      { left: 52, right: 16, top: TOP_PX, height: upper },
      { left: 52, right: 16, top: TOP_PX + upper + GAP_PX, height: lower },
    ],
    xAxis: [0, 1].map((i) => ({
      type: 'time', gridIndex: i, axisLabel: { show: i === 1, hideOverlap: true }, axisTick: { show: i === 1 },
      splitLine: { show: false },
    })),
    yAxis: [
      { type: 'value', gridIndex: 0, scale: true, splitNumber: 3, name: 'Fitness and fatigue (points)',
        nameLocation: 'end', nameGap: 8, nameTextStyle: { align: 'left', fontWeight: 'bold' } },
      { type: 'value', gridIndex: 1, name: percentForm ? 'Form (% of fitness)' : 'Form (points)', nameLocation: 'end',
        nameGap: 8, nameTextStyle: { align: 'left', fontWeight: 'bold' },
        ...(axis === null ? { scale: true, splitNumber: 3 } : { min: axis.min, max: axis.max, interval: axis.step }) },
    ],
    axisPointer: { link: [{ xAxisIndex: 'all' }], label: { show: false } },
    tooltip: tooltip((params: unknown) => {
      const first = Array.isArray(params) ? params[0] : params
      const x = (first as { value?: [number, number] } | undefined)?.value?.[0]
      const i = typeof x === 'number' ? at.get(x) : undefined
      if (i === undefined) return ''
      const day = data.days[i]
      const building = from === null || day < from
      const lines = [
        `${formatDay(day)}${building ? ' (still building up)' : ''}`,
        `Fitness: ${pointsOne(data.fitness[i])}`,
        `Fatigue: ${pointsOne(data.fatigue[i])}`,
        `Form: ${data.form[i] === null ? 'none' : formText(data.form[i])}`,
      ]
      if (data.usual !== null) lines.push(`Usual level: ${data.usual[i] === null ? 'none' : percent(data.usual[i])}`)
      lines.push('Click or tap to see what moved it')
      return lines.join('\n')
    }),
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], filterMode: 'none' },
      { type: 'slider', xAxisIndex: [0, 1], filterMode: 'none', bottom: 12, height: 20, showDataShadow: false },
    ],
    series: [
      ...line('fitness', 0, 'fitness', COLOURS.fitness),
      ...line('fatigue', 0, 'fatigue', COLOURS.fatigue),
      ...line('form', 1, 'form', COLOURS.form),
      ...usual,
      marks(0),
      marks(1),
    ],
  } as ChartOption
}

/** The zoom window ECharts holds, as "start end" (percent of the days). */
function zoomOf(chart: ECharts): string {
  const found = (chart.getOption().dataZoom as { start?: number; end?: number }[] | undefined)?.[0]
  return `${found?.start ?? 0} ${found?.end ?? 100}`
}

/** The form axis's lowest and highest value as ECharts drew them: the values at the form plot's bottom and top
 * edges, rounded to a tenth ("" before it has drawn). */
function formAxisOf(chart: ECharts, wide: boolean): string {
  const { upper, lower } = heights(wide)
  const top = TOP_PX + upper + GAP_PX
  const [bottom, high] = [top + lower, top].map((y) => chart.convertFromPixel({ yAxisIndex: 1 }, y))
  return typeof bottom === 'number' && typeof high === 'number' ? `${bottom.toFixed(1)} ${high.toFixed(1)}` : ''
}

export default function FitnessChart({ data, chosen, onChoose, axis }: {
  data: Answer
  chosen: Day | null
  onChoose: (day: Day) => void
  axis: FormAxis | null // the form axis's range (fitnessSeries.formAxis); null: it follows the values shown
}) {
  const box = useRef<HTMLDivElement>(null)
  const chartRef = useRef<ECharts | null>(null)
  const wide = useWide()
  const [ready, setReady] = useState(false)
  const [drawnAs, setDrawnAs] = useState({ zoom: '', formAxis: '' })
  const latest = useRef({ data, onChoose, wide })
  latest.current = { data, onChoose, wide }

  // The chart itself, once; a click or a tap on a day of either plot chooses it.
  useEffect(() => {
    if (box.current === null) return undefined
    const { chart, stop } = newChart(box.current)
    chartRef.current = chart
    // Said again only when it changed ('finished' comes after every frame, a hover's too).
    const said = (zoom: string, formAxis: string) => setDrawnAs((was) =>
      (was.zoom === zoom && was.formAxis === formAxis ? was : { zoom, formAxis }))
    chart.on('finished', () => {
      setReady(true)
      said(zoomOf(chart), formAxisOf(chart, latest.current.wide))
    })
    chart.getZr().on('click', (event: { offsetX: number; offsetY: number }) => {
      const point = [event.offsetX, event.offsetY]
      if (!chart.containPixel({ gridIndex: [0, 1] }, point)) return
      const ms = chart.convertFromPixel({ xAxisIndex: 0 }, event.offsetX)
      const day = dayAt(latest.current.data.days, typeof ms === 'number' ? ms : Number.NaN)
      if (day !== null) latest.current.onChoose(day)
    })
    return () => {
      stop()
      chartRef.current = null
    }
  }, [])

  // Drawn again when the data or the chosen day changes: new data (another sport or range) from scratch, a newly
  // chosen day with the zoom kept where it is (the series replaced, the rest merged).
  const drawn = useRef<Answer | null>(null)
  useEffect(() => {
    const chart = chartRef.current
    if (chart === null) return
    setReady(false)
    const fresh = drawn.current !== data
    chart.setOption(optionOf(data, chosen, wide, axis), fresh ? { notMerge: true } : { replaceMerge: ['series'] })
    drawn.current = data
    chart.resize()
  }, [data, chosen, wide, axis])

  const sport = data.form_unit === 'percent'
  return (
    <div
      ref={box}
      role="img"
      aria-label={`Fitness, fatigue and form${sport ? ', with the usual level of form' : ''}, day by day`}
      data-chart={ready ? 'ready' : 'loading'}
      data-scope={data.scope}
      data-days={data.days.length}
      data-chosen={chosen ?? ''}
      data-zoom={ready ? drawnAs.zoom : undefined}
      data-form-axis={ready ? drawnAs.formAxis : undefined}
      className="w-full"
      // The height follows the screen. React sets it through the DOM (CSSOM), which the policy allows: it refuses
      // style attributes in markup only.
      style={{ height: `${heights(wide).total}px` }}
    />
  )
}

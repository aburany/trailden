// The form chart (step 7c): one scope's fitness and fatigue (points) above its form, with a sport's usual level of
// form next to it (percent, dashed); the classic number's form is in points, and its usual level is always 0: a
// dashed zero line. Nothing else is drawn on it: no shaded zone, no band, no word of risk (Ákos, 7c): form is
// shown as it is stored, next to its usual level.
//
// A number before the day it is settled from (the first 126 days of the history) is still building up: drawn
// faint and dashed (fitnessSeries.ts), never hidden. Zoom with the wheel, a pinch or the slider (on the days the
// page loaded: no call). A click or a tap on a day chooses it (`onChoose`): the page explains it below, and the
// chart marks it with a line. Loaded only through lazyPage: ECharts' chunk (chart/setup.ts).
//
// When drawn it says so on its container (the browser check reads it): data-chart="ready", data-scope,
// data-days (the days drawn), data-chosen (the day marked). Whether the usual level is drawn the check reads
// from the canvas itself (its colour, colours.ts), not from here.
import type { ECharts } from 'echarts/core'
import { useEffect, useRef, useState } from 'react'
import type { FitnessChart as Answer } from '../api/fitness'
import { dayToUtcMs, formatDay, percent, pointsOne, type Day } from '../format/units'
import { COLOURS } from './colours'
import { dayAt, modelSettledFrom, pairs, splitSettled } from './fitnessSeries'
import { BASE, newChart, tooltip, type ChartOption } from './setup'

const TOP_PX = 32
const GAP_PX = 52
const SLIDER_PX = 56

function heights(wide: boolean): { upper: number; lower: number; total: number } {
  const upper = wide ? 170 : 130
  const lower = wide ? 140 : 110
  return { upper, lower, total: TOP_PX + upper + GAP_PX + lower + SLIDER_PX }
}

function optionOf(data: Answer, chosen: Day | null, wide: boolean): ChartOption {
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
      { type: 'value', gridIndex: 1, scale: true, splitNumber: 3,
        name: percentForm ? 'Form (% of fitness)' : 'Form (points)', nameLocation: 'end', nameGap: 8,
        nameTextStyle: { align: 'left', fontWeight: 'bold' } },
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

export default function FitnessChart({ data, chosen, onChoose }: {
  data: Answer
  chosen: Day | null
  onChoose: (day: Day) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const chartRef = useRef<ECharts | null>(null)
  const [wide] = useState(() => window.innerWidth >= 640)
  const [ready, setReady] = useState(false)
  const latest = useRef({ data, onChoose })
  latest.current = { data, onChoose }

  // The chart itself, once; a click or a tap on a day of either plot chooses it.
  useEffect(() => {
    if (box.current === null) return undefined
    const { chart, stop } = newChart(box.current)
    chartRef.current = chart
    chart.on('finished', () => setReady(true))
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
    chart.setOption(optionOf(data, chosen, wide), fresh ? { notMerge: true } : { replaceMerge: ['series'] })
    drawn.current = data
    chart.resize()
  }, [data, chosen, wide])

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
      className="w-full"
      // The height follows the screen. React sets it through the DOM (CSSOM), which the policy allows: it refuses
      // style attributes in markup only.
      style={{ height: `${heights(wide).total}px` }}
    />
  )
}

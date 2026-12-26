// The weight chart (session 1.9): a dot for each day's weight and the smoothed line through them, broken where more
// than two weeks have no weight (weightText.ts, `shown`). No goal line, no band and no colour that judges.
// Loaded only through lazyPage: ECharts' chunk (setup.ts).
//
// When drawn it says so on its container (the browser check reads it): data-chart="ready", data-days (dots drawn),
// data-lines (the pieces of the line).
import type { ECharts } from 'echarts/core'
import { useEffect, useRef, useState } from 'react'
import { dayToUtcMs, formatDay, utcMsToDay } from '../format/units'
import { kilogramAxis, kilograms, type Shown } from '../pages/weightText'
import { WEIGHT_COLOURS } from './colours'
import { BASE, newChart, tooltip, type ChartOption } from './setup'

const A_DAY_MS = 86_400_000

function optionOf(data: Shown): ChartOption {
  const at = new Map(data.days.map((day, i) => [dayToUtcMs(day), i]))
  const values = (of: (number | null)[]) => data.days.map((day, i) => [dayToUtcMs(day), of[i]])
  // A piece of the line that is one day long has nothing to be drawn between: its dot is all there is.
  return {
    ...BASE,
    grid: { left: 44, right: 12, top: 28, bottom: 28 },
    xAxis: { type: 'time', min: dayToUtcMs(data.from), max: dayToUtcMs(data.to), minInterval: A_DAY_MS, axisLabel: { hideOverlap: true }, splitLine: { show: false } },
    yAxis: {
      type: 'value', scale: true, splitNumber: 4, minInterval: 0.5, name: 'kg', nameLocation: 'end', nameGap: 8,
      ...kilogramAxis(data.weights),
      nameTextStyle: { align: 'right', fontWeight: 'bold' },
    },
    axisPointer: { label: { show: false } },
    tooltip: tooltip((params: unknown) => {
      const first = Array.isArray(params) ? params[0] : params
      const x = (first as { value?: [number, number] } | undefined)?.value?.[0]
      const i = typeof x === 'number' ? at.get(x) : undefined
      const [weight, smooth] = i === undefined ? [null, null] : [data.weights[i], data.smoothed[i]]
      if (typeof x !== 'number' || weight === null || smooth === null) return ''
      return `${formatDay(utcMsToDay(x))}\nWeight: ${kilograms(weight)}\nSmoothed: ${kilograms(smooth)}`
    }),
    series: [
      { id: 'day', type: 'line', data: values(data.weights), showSymbol: true, showAllSymbol: true, symbol: 'circle',
        symbolSize: data.days.length > 200 ? 3 : data.days.length > 20 ? 5 : 7, lineStyle: { width: 0 }, itemStyle: { color: WEIGHT_COLOURS.day } },
      { id: 'smoothed', type: 'line', data: values(data.smoothed), showSymbol: false, connectNulls: false,
        lineStyle: { color: WEIGHT_COLOURS.smoothed, width: 2 }, itemStyle: { color: WEIGHT_COLOURS.smoothed } },
    ],
  } as ChartOption
}

export default function WeightChart({ data }: { data: Shown }) {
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
    chartRef.current?.setOption(optionOf(data), { notMerge: true })
  }, [data])

  return (
    <div
      ref={box}
      role="img"
      aria-label="Your weight, day by day, with the smoothed line"
      data-chart={ready ? 'ready' : 'loading'}
      data-days={data.weights.filter((weight) => weight !== null).length}
      data-lines={data.starts}
      className="h-72 w-full sm:h-80"
    />
  )
}

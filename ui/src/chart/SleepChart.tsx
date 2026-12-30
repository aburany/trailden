// The chart of the nights: a bar for how long he slept, and under it, on the same days, a bar for that day's training load:
// two plots with an axis each. Over a year a bar is a week (sleepText.ts, `shown`). No goal line, no band and no colour that
// judges. Loaded only through lazyPage: ECharts' chunk (setup.ts).
//
// When drawn it says so on its container (the browser check reads it): data-chart="ready", data-bars (bars with a
// night), data-loads (bars with a load).
import type { ECharts } from 'echarts/core'
import { useEffect, useRef, useState } from 'react'
import { formatDay } from '../format/units'
import { barText, type Shown } from '../pages/sleepText'
import { SLEEP_COLOURS } from './colours'
import { BASE, newChart, tooltip, type ChartOption } from './setup'

const TWO_HOURS = 2

function optionOf(data: Shown): ChartOption {
  const words = { color: SLEEP_COLOURS.words }
  const grid = { left: 34, right: 8 }
  const axis = { type: 'category', data: data.days, axisTick: { show: false }, axisLine: { lineStyle: { color: SLEEP_COLOURS.grid } } } as const
  const name = { nameLocation: 'end', nameGap: 10, nameTextStyle: { ...words, align: 'left', padding: [0, 0, 0, -30], fontWeight: 'bold' } } as const
  const splitLine = { lineStyle: { color: SLEEP_COLOURS.grid } }
  const bar = { type: 'bar', barMaxWidth: 22, barCategoryGap: data.days.length > 60 ? '15%' : '25%' } as const
  return {
    ...BASE,
    grid: [{ ...grid, top: 28, height: '52%' }, { ...grid, bottom: 26, height: '18%' }],
    xAxis: [
      { ...axis, gridIndex: 0, axisLabel: { show: false } },
      { ...axis, gridIndex: 1, axisLabel: { ...words, hideOverlap: true, formatter: (day: string) => formatDay(day).split(' ').slice(1, 3).join(' ') } },
    ],
    yAxis: [
      { type: 'value', gridIndex: 0, min: 0, interval: TWO_HOURS, axisLabel: words, splitLine, name: data.weekly ? 'Hours asleep a night, average of the week' : 'Hours asleep', ...name },
      { type: 'value', gridIndex: 1, min: 0, splitNumber: 2, axisLabel: words, splitLine, name: data.weekly ? 'Training load of the week' : 'Training load of the day', ...name },
    ],
    axisPointer: { link: [{ xAxisIndex: 'all' }], label: { show: false }, type: 'shadow' },
    tooltip: tooltip((params: unknown) => {
      const first = Array.isArray(params) ? params[0] : params
      const i = (first as { dataIndex?: number } | undefined)?.dataIndex
      return i === undefined ? '' : barText(data, i)
    }),
    series: [
      { ...bar, id: 'asleep', xAxisIndex: 0, yAxisIndex: 0, itemStyle: { color: SLEEP_COLOURS.asleep, borderRadius: [2, 2, 0, 0] },
        data: data.asleep.map((seconds) => seconds === null ? null : seconds / 3600) },
      { ...bar, id: 'load', xAxisIndex: 1, yAxisIndex: 1, itemStyle: { color: SLEEP_COLOURS.load, borderRadius: [2, 2, 0, 0] }, data: data.load },
    ],
  } as ChartOption
}

export default function SleepChart({ data }: { data: Shown }) {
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
      aria-label={data.weekly ? 'Your sleep, week by week, with the training load of each week under it'
        : 'Your sleep, night by night, with the training load of each day under it'}
      data-chart={ready ? 'ready' : 'loading'}
      data-bars={data.asleep.filter((one) => one !== null).length}
      data-loads={data.load.filter((one) => one !== null).length}
      className="h-88 w-full sm:h-96"
    />
  )
}

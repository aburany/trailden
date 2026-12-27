// A workout's charts (step 7b): its cleaned streams (series.ts: speed or pace by sport, heart rate, power,
// altitude, cadence; each with the band from the lowest to the highest value of its buckets), stacked, on one x
// axis of time or distance (a switch). Zooming (the wheel, a pinch, or the slider below) asks the server again for
// the window shown, in finer buckets, down to the seconds themselves; "Whole workout" goes back. The second
// under the pointer goes to the page (`onHover`), which shows that place on the map; leaving the chart clears it.
// Loaded only through lazyPage: ECharts is in its own chunk.
//
// When drawn it says so on its container (the browser check reads it): data-chart="ready", data-channels (the
// channels drawn), data-axis, data-window ("whole" or the seconds asked for) and data-window-drawn (the window
// whose finer buckets are drawn), data-bucket-s (the width of the finest buckets drawn).
import type { ECharts } from 'echarts/core'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useWorkoutChart, type ChartData, type ChartWindow } from '../api/workout'
import { Button } from '../catalyst/button'
import { Text } from '../catalyst/text'
import type { Sport } from '../sport'
import { Problem } from '../pages/Problem'
import { channelsOf, hasDistanceAxis, merged, onStep, secondAt, windowOf, xMax, xStep, xText, xValues, type Channel, type XAxisKind } from './series'
import { BASE, newChart, tooltip, type ChartOption } from './setup'

const COLOURS: Record<Channel['key'], string> = {
  speed: '#2563eb', // blue-600
  heart_rate: '#dc2626', // red-600
  power: '#d97706', // amber-600
  altitude: '#16a34a', // green-600
  cadence: '#7c3aed', // violet-600
}
const LEFT_PX = 56 // the y axis' labels
const RIGHT_PX = 16
const ROW_PX = 140 // one channel's chart
const TOP_PX = 24
const SLIDER_PX = 56 // the zoom slider and its labels
const ZOOM_WAIT_MS = 350 // a zoom settles before the server is asked

type Zoom = { start: number; end: number } // percent of the x axis

function pairs(xs: (number | null)[], values: (number | null)[]): [number, number | null][] {
  const out: [number, number | null][] = []
  xs.forEach((x, i) => {
    if (x !== null) out.push([x, values[i] ?? null])
  })
  return out
}

/** The chart's option: one grid per channel, stacked, sharing the x axis, the zoom and the pointer. */
function optionOf(data: ChartData, channels: Channel[], axis: XAxisKind, zoom: Zoom, width: number): ChartOption {
  const xs = xValues(data, axis)
  const max = xMax(data, axis)
  const all = channels.map((_, i) => i)
  const last = channels.length - 1
  const step = xStep((max * (zoom.end - zoom.start)) / 100, width - LEFT_PX - RIGHT_PX, axis)
  return {
    ...BASE,
    grid: channels.map((_, i) => ({ left: LEFT_PX, right: RIGHT_PX, top: TOP_PX + i * ROW_PX, height: ROW_PX - 44 })),
    xAxis: channels.map((_, i) => ({
      type: 'value', gridIndex: i, min: 0, max, interval: step,
      axisLabel: {
        show: i === last, formatter: (value: number) => (onStep(value, step) ? xText(value, axis) : ''), hideOverlap: true,
      },
      axisTick: { show: i === last },
      splitLine: { show: false },
    })),
    yAxis: channels.map((channel, i) => ({
      type: 'value', gridIndex: i, scale: true, inverse: channel.inverse, splitNumber: 2,
      max: channel.axisMax ?? undefined,
      // The name above the plot: on an inverse axis (pace) its start is at the top.
      name: `${channel.name} (${channel.unit.replace(/^\//, 'per ')})`, nameLocation: channel.inverse ? 'start' : 'end',
      nameGap: 8, nameTextStyle: { align: 'left', fontWeight: 'bold' },
      axisLabel: { formatter: (value: number) => channel.label(value) },
    })),
    axisPointer: { link: [{ xAxisIndex: 'all' }], label: { show: false } },
    tooltip: tooltip((params: unknown) => {
      const first = Array.isArray(params) ? params[0] : params
      const x = (first as { value?: [number, number] } | undefined)?.value?.[0]
      if (typeof x !== 'number') return ''
      let at = 0
      xs.forEach((value, i) => {
        if (value !== null && Math.abs(value - x) < Math.abs((xs[at] ?? Infinity) - x)) at = i
      })
      const lines = channels.map((channel) => {
        const value = channel.mean[at]
        return `${channel.name}: ${value === null ? '–' : channel.text(value)}`
      })
      return [xText(x, axis), ...lines].join('\n')
    }),
    dataZoom: [
      { type: 'inside', xAxisIndex: all, filterMode: 'none', start: zoom.start, end: zoom.end },
      {
        type: 'slider', xAxisIndex: all, filterMode: 'none', start: zoom.start, end: zoom.end, bottom: 12,
        height: 20, showDataShadow: false, labelFormatter: (value: number) => xText(value, axis),
      },
    ],
    series: channels.flatMap((channel, i) => {
      const colour = COLOURS[channel.key]
      const band = channel.low.map((low, j) => {
        const high = channel.high[j]
        return low === null || high === null ? null : high - low
      })
      const common = { xAxisIndex: i, yAxisIndex: i, showSymbol: false, connectNulls: false } as const
      // Stacked whatever their signs (`all`): ECharts' default stacks a value only on one of the same sign, so a
      // band below 0 (an altitude below sea level) would start at 0 instead of at its lowest value.
      const stacked = { stack: `band-${channel.key}`, stackStrategy: 'all' } as const
      return [
        // The band from the lowest to the highest value of each bucket: the lowest, then the rest on top.
        { ...common, ...stacked, id: `low-${channel.key}`, type: 'line', data: pairs(xs, channel.low),
          lineStyle: { opacity: 0 }, silent: true, tooltip: { show: false } },
        { ...common, ...stacked, id: `band-${channel.key}`, type: 'line', data: pairs(xs, band),
          lineStyle: { opacity: 0 }, areaStyle: { color: colour, opacity: 0.15 }, silent: true },
        { ...common, id: `mean-${channel.key}`, type: 'line', name: channel.name, data: pairs(xs, channel.mean),
          lineStyle: { color: colour, width: 1.5 }, itemStyle: { color: colour } },
      ]
    }),
  } as ChartOption
}

/** One side of the x axis switch: outlined when chosen. */
function AxisButton({ active, onClick, kind, children }: {
  active: boolean
  onClick: () => void
  kind: XAxisKind
  children: string
}) {
  return active
    ? <Button outline aria-pressed onClick={onClick} data-axis-button={kind}>{children}</Button>
    : <Button plain aria-pressed={false} onClick={onClick} data-axis-button={kind}>{children}</Button>
}

export default function WorkoutCharts({ id, sport, avgCadence, onHover }: {
  id: number
  sport: Sport
  avgCadence: number | null // as recorded: whether a cadence on foot counts one leg or both (sport.ts)
  onHover: (second: number | null) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const chartRef = useRef<ECharts | null>(null)
  const [points] = useState(() => Math.max(200, Math.min(2000, Math.round(window.innerWidth))))
  const [chosenAxis, setAxis] = useState<XAxisKind>('time')
  const [win, setWin] = useState<ChartWindow>(null)
  const [zoom, setZoom] = useState<Zoom>({ start: 0, end: 100 })
  const [ready, setReady] = useState(false)
  const whole = useWorkoutChart(id, points, null)
  const part = useWorkoutChart(win === null ? null : id, points, win)
  const wholeChart = whole.data?.chart ?? null
  const partChart = win !== null ? part.data?.chart ?? null : null
  const data = useMemo(() => (wholeChart === null ? null : merged(wholeChart, partChart)), [wholeChart, partChart])
  const channels = useMemo(() => (data === null ? [] : channelsOf(data, sport, avgCadence)), [data, sport, avgCadence])
  const hasDistance = hasDistanceAxis(wholeChart)
  // A distance chosen and then gone (worked out again without one): time, never an axis without a switch.
  const axis: XAxisKind = hasDistance ? chosenAxis : 'time'
  // What the handlers read: the latest, without making the chart again.
  const latest = useRef({ data, axis, onHover })
  latest.current = { data, axis, onHover }

  // The chart itself, once; its events.
  useEffect(() => {
    if (box.current === null) return undefined
    const { chart, stop } = newChart(box.current)
    chartRef.current = chart
    let waiting: number | undefined
    let frame: number | undefined
    chart.on('finished', () => setReady(true))
    chart.on('datazoom', () => {
      const found = (chart.getOption().dataZoom as { start?: number; end?: number }[] | undefined)?.[0]
      const start = found?.start ?? 0
      const end = found?.end ?? 100
      window.clearTimeout(waiting)
      waiting = window.setTimeout(() => {
        setZoom({ start, end })
        const { data: current, axis: kind } = latest.current
        if (current === null) return
        const max = xMax(current, kind)
        setWin(windowOf(current, kind, (max * start) / 100, (max * end) / 100))
      }, ZOOM_WAIT_MS)
    })
    chart.on('updateAxisPointer', (event: unknown) => {
      const info = (event as { axesInfo?: { axisDim: string; value: number }[] }).axesInfo ?? []
      const x = info.find((item) => item.axisDim === 'x')?.value
      const { data: current, axis: kind, onHover: tell } = latest.current
      if (typeof x !== 'number' || current === null) return
      const second = secondAt(current, kind, x)
      if (frame !== undefined) window.cancelAnimationFrame(frame)
      frame = window.requestAnimationFrame(() => tell(second))
    })
    chart.getZr().on('globalout', () => {
      if (frame !== undefined) window.cancelAnimationFrame(frame)
      latest.current.onHover(null)
    })
    return () => {
      window.clearTimeout(waiting)
      if (frame !== undefined) window.cancelAnimationFrame(frame)
      stop()
      chartRef.current = null
    }
  }, [])

  // The data: drawn again when it, the axis or the zoom changes (the zoom kept where it is).
  useEffect(() => {
    const chart = chartRef.current
    if (chart === null || data === null) return
    setReady(false)
    chart.setOption(optionOf(data, channels, axis, zoom, box.current?.clientWidth ?? 0), { notMerge: true })
    chart.resize()
  }, [data, channels, axis, zoom])

  const switchAxis = (to: XAxisKind) => {
    setAxis(to)
    setWin(null)
    setZoom({ start: 0, end: 100 })
  }
  const height = channels.length * ROW_PX + TOP_PX + SLIDER_PX
  const drawnWindow = partChart === null ? 'whole' : `${partChart.first_s}-${partChart.last_s}`
  return (
    <div data-charts="">
      <div className="flex flex-wrap items-center gap-2">
        {hasDistance && (
          <span className="isolate inline-flex gap-1" role="group" aria-label="The x axis">
            <AxisButton active={axis === 'time'} onClick={() => switchAxis('time')} kind="time">Time</AxisButton>
            <AxisButton active={axis === 'distance'} onClick={() => switchAxis('distance')} kind="distance">
              Distance
            </AxisButton>
          </span>
        )}
        {win !== null && (
          <Button plain onClick={() => { setWin(null); setZoom({ start: 0, end: 100 }) }} data-zoom-reset="">
            Whole workout
          </Button>
        )}
      </div>
      {whole.isError && <div className="mt-3"><Problem error={whole.error} retry={() => void whole.refetch()} /></div>}
      {whole.data?.chart === null && (
        <Text className="mt-3" data-chart-problem={whole.data.problem ?? ''}>
          The streams of this workout can&apos;t be read right now ({whole.data.problem}).
        </Text>
      )}
      {data !== null && channels.length === 0 && (
        <Text className="mt-3" data-chart="empty">Nothing to chart: the file recorded no speed, heart rate or power.</Text>
      )}
      <div
        ref={box}
        role="img"
        aria-label={`Charts of ${channels.map((channel) => channel.name.toLowerCase()).join(', ')}`}
        data-chart={ready && data !== null ? 'ready' : 'loading'}
        data-channels={channels.map((channel) => channel.key).join(',')}
        data-axis={axis}
        data-window={win === null ? 'whole' : `${win.first}-${win.last}`}
        data-window-drawn={drawnWindow}
        data-bucket-s={data?.bucket_s ?? ''}
        className="mt-3 w-full"
        // The height follows the channels. React sets it through the DOM (CSSOM), which the policy allows: it
        // refuses style attributes in markup only.
        style={{ height: `${height}px` }}
      />
    </div>
  )
}

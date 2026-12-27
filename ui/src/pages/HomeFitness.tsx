// Home, fitness: today's fitness, fatigue and form with the Fitness page's own names and digits (fitnessNumbers.ts),
// and a small line of the last six weeks that leads there. The lines are the Fitness page's: its two colours, and
// faint and dashed while the numbers are still building up. The numbers of the day under the pointer are in the line
// of text above the chart; without a pointer they are the last day's.
import { useState, type PointerEvent } from 'react'
import type { HomeAnswer } from '../api/home'
import { Stats } from '../blocks/stats'
import { Subheading } from '../catalyst/heading'
import { Link } from '../catalyst/link'
import { Text } from '../catalyst/text'
import { COLOURS } from '../chart/colours'
import { buildingUp, modelSettledFrom } from '../chart/fitnessSeries'
import { indexAt, pathOf, scaleOf, xOf, yOf } from '../chart/smallLine'
import { fitnessStats } from '../fitnessNumbers'
import { formatDay, pointsOne } from '../format/units'

type Chart = HomeAnswer['fitness']
const LINES = [['fatigue', 'Fatigue'], ['fitness', 'Fitness']] as const // fitness last: drawn on top

function SmallChart({ chart }: { chart: Chart }) {
  const [at, setAt] = useState<number | null>(null)
  const { days } = chart
  const shown = at !== null && at < days.length ? at : days.length - 1
  const scale = scaleOf([...chart.fitness, ...chart.fatigue])
  // The first settled day; the faint part ends on it, so the two meet.
  const settledFrom = modelSettledFrom(chart.settled_from)
  const found = settledFrom === null ? days.length : days.findIndex((day) => day >= settledFrom)
  const settled = found === -1 ? days.length : found
  const move = (event: PointerEvent<HTMLElement>) => {
    if (event.pointerType === 'touch') return // a tap opens the Fitness page
    const box = event.currentTarget.getBoundingClientRect()
    setAt(indexAt((event.clientX - box.left) / box.width, days.length))
  }
  return (
    <Link href="/fitness" className="mt-4 block rounded-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-500" data-home-chart=""
      aria-label={`Fitness and fatigue of the last six weeks, ${formatDay(days[0])} to ${formatDay(days[days.length - 1])}: open the Fitness page`}>
      <p className="flex flex-wrap gap-x-4 text-xs/5 text-zinc-600 tabular-nums dark:text-zinc-400" data-chart-day={days[shown]}>
        <span>{formatDay(days[shown])}</span>
        {[...LINES].reverse().map(([key, name]) => (
          <span key={key} className="inline-flex items-center gap-x-1.5">
            <svg aria-hidden="true" viewBox="0 0 16 2" className="h-0.5 w-4"><rect width="16" height="2" fill={COLOURS[key]} /></svg>
            {name} {pointsOne(chart[key][shown])}
          </span>
        ))}
      </p>
      <div className="relative mt-2 h-32 pr-8">
        <div className="relative h-full" onPointerMove={move} onPointerLeave={() => setAt(null)}>
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 size-full overflow-visible" aria-hidden="true">
            {scale.lines.map((line) => (
              <line key={line} x1="0" x2="100" y1={yOf(line, scale)} y2={yOf(line, scale)} vectorEffect="non-scaling-stroke"
                className="stroke-zinc-950/10 dark:stroke-white/10" strokeWidth="1" />
            ))}
            {at !== null && (
              <line x1={xOf(shown, days.length)} x2={xOf(shown, days.length)} y1="0" y2="100" vectorEffect="non-scaling-stroke"
                className="stroke-zinc-400 dark:stroke-zinc-500" strokeWidth="1" />
            )}
            {LINES.map(([key]) => (
              <g key={key} fill="none" stroke={COLOURS[key]} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round">
                {settled > 0 && (
                  <path data-line={`${key}-building`} d={pathOf(chart[key], scale, 0, Math.min(settled, days.length - 1))}
                    vectorEffect="non-scaling-stroke" strokeDasharray="4 4" opacity="0.6" />
                )}
                {settled < days.length && (
                  <path data-line={key} d={pathOf(chart[key], scale, settled)} vectorEffect="non-scaling-stroke" />
                )}
              </g>
            ))}
          </svg>
        </div>
        {scale.lines.map((line) => (
          <span key={line} aria-hidden="true" style={{ top: `${yOf(line, scale)}%` }}
            className="absolute right-0 -translate-y-1/2 text-xs/4 text-zinc-500 tabular-nums dark:text-zinc-400">
            {line.toLocaleString('en-GB')}
          </span>
        ))}
      </div>
      <p aria-hidden="true" className="mt-1 flex justify-between pr-8 text-xs/5 text-zinc-500 dark:text-zinc-400">
        <span>{formatDay(days[0])}</span><span>{formatDay(days[days.length - 1])}</span>
      </p>
    </Link>
  )
}

export function HomeFitness({ chart, today }: { chart: Chart; today: string }) {
  const last = chart.days.length - 1
  const building = buildingUp(chart.days, modelSettledFrom(chart.settled_from))
  const day = chart.days[last]
  // On the day itself; a workout dated tomorrow already (a trip east) has numbers too, but today is what is asked.
  const at = chart.days.includes(today) ? chart.days.indexOf(today) : last
  return (
    <section aria-labelledby="fitness-heading" data-home="fitness" data-fitness-day={chart.days[at] ?? ''}>
      <Subheading id="fitness-heading">Fitness, fatigue and form</Subheading>
      {last < 0 ? (
        <Text className="mt-1">No numbers yet: they come once a workout is worked out.</Text>
      ) : (
        <>
          <Text className="mt-1">
            {chart.days[at] === today ? 'Today, all sports together.' : `On ${formatDay(day)}, the last day worked out, all sports together.`}
            {building !== null && building.until === null
              && ' Still building up: the history behind these numbers is under 126 days, too short to trust them yet.'}
          </Text>
          <Stats className="mt-3" data-fitness-numbers="" stats={fitnessStats({
            unit: chart.form_unit, fitness: chart.fitness[at], fatigue: chart.fatigue[at], form: chart.form[at],
            formFrom: chart.days[at] === today ? 'yesterday' : 'the day before',
          })} />
          <SmallChart chart={chart} />
        </>
      )}
    </section>
  )
}
